import base64
import os
import subprocess
import tempfile
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.config import settings


ALLOWED_MEDIA_DOMAINS = ("facebook.com", "fbcdn.net", "fbsbx.com", "cdninstagram.com")
MAX_MEDIA_BYTES = 20 * 1024 * 1024


def safe_media_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower().rstrip(".")
        allowed_host = any(host == domain or host.endswith("." + domain) for domain in ALLOWED_MEDIA_DOMAINS)
        return (
            parsed.scheme == "https"
            and allowed_host
            and parsed.username is None
            and parsed.password is None
            and parsed.port in (None, 443)
        )
    except ValueError:
        return False


async def download_media(url: str, limit: int = MAX_MEDIA_BYTES):
    if not safe_media_url(url):
        raise ValueError("Media URL host is not allowed")

    headers = {}
    if "graph.facebook.com" in (urlparse(url).hostname or ""):
        headers["Authorization"] = f"Bearer {settings.meta_page_access_token or settings.meta_access_token}"

    chunks = []
    size = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(35, connect=10), follow_redirects=False) as client:
        async with client.stream("GET", url, headers=headers) as response:
            response.raise_for_status()
            declared = response.headers.get("content-length")
            if declared and int(declared) > limit:
                raise ValueError("Media exceeds size limit")
            async for chunk in response.aiter_bytes():
                size += len(chunk)
                if size > limit:
                    raise ValueError("Media exceeds size limit")
                chunks.append(chunk)
            mime = response.headers.get("content-type", "application/octet-stream").split(";")[0].lower()
    return b"".join(chunks), mime


async def inspect_image(data: bytes, mime: str) -> str:
    if not settings.ai_api_key:
        return "Image received. Configure AI_API_KEY for visual understanding."
    if mime not in ("image/jpeg", "image/png", "image/webp", "image/gif"):
        return "Image received, but its format is not supported for AI visual analysis."

    encoded = base64.b64encode(data).decode("ascii")
    async with httpx.AsyncClient(timeout=httpx.Timeout(50, connect=10)) as client:
        response = await client.post(
            settings.ai_base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {settings.ai_api_key}"},
            json={
                "model": settings.ai_model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Describe this image accurately and concisely. Mention visible text "
                            "and notable objects. Do not infer sensitive personal traits."
                        ),
                    },
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": "Describe this image."},
                            {
                                "type": "image_url",
                                "image_url": {"url": f"data:{mime};base64,{encoded}"},
                            },
                        ],
                    },
                ],
                "max_tokens": 280,
            },
        )
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()


async def transcribe_audio(data: bytes, filename: str = "voice.ogg", mime_type: str = "audio/ogg") -> str:
    if not settings.ai_api_key:
        return "Voice note received. Configure AI_API_KEY to enable transcription."

    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
        response = await client.post(
            settings.ai_base_url.rstrip("/") + "/audio/transcriptions",
            headers={"Authorization": f"Bearer {settings.ai_api_key}"},
            data={"model": "whisper-1"},
            files={"file": (filename, data, mime_type)},
        )
        response.raise_for_status()
        return response.json().get("text", "").strip() or "No speech detected."


async def inspect_video(data: bytes) -> str:
    with tempfile.TemporaryDirectory() as directory:
        source = os.path.join(directory, "clip.mp4")
        audio_path = os.path.join(directory, "audio.mp3")
        frame_path = os.path.join(directory, "frame.jpg")
        with open(source, "wb") as output:
            output.write(data)

        visual = "Could not extract a preview frame."
        try:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-ss", "1", "-i", source,
                 "-frames:v", "1", "-q:v", "4", frame_path],
                check=True, capture_output=True, timeout=35,
            )
            with open(frame_path, "rb") as frame:
                visual = await inspect_image(frame.read(), "image/jpeg")
        except (OSError, subprocess.SubprocessError, ValueError, httpx.HTTPError):
            pass

        transcript = "Audio extraction/transcription unavailable."
        try:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", source, "-vn", "-t", "90",
                 "-ac", "1", "-b:a", "64k", audio_path],
                check=True, capture_output=True, timeout=45,
            )
            with open(audio_path, "rb") as audio:
                transcript = await transcribe_audio(audio.read(), "video-audio.mp3", "audio/mpeg")
        except (OSError, subprocess.SubprocessError, ValueError, httpx.HTTPError):
            pass

        return f"Video visual summary: {visual}\nVideo audio transcript: {transcript}"


VOICE_MIME_EXTENSIONS = {
    "audio/aac": ".aac",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/webm": ".webm",
    "audio/x-m4a": ".m4a",
}


def voice_extension_for_mime(value: str) -> str | None:
    """Return a safe extension for a supported audio upload MIME type."""
    mime = (value or "").split(";", 1)[0].strip().lower()
    return VOICE_MIME_EXTENSIONS.get(mime)


def normalize_voice_audio(data: bytes, mime: str) -> tuple[bytes, str, str]:
    """Normalize audio to MP3 when FFmpeg is available; otherwise preserve input."""
    if not data:
        raise ValueError("Audio data is empty")
    try:
        result = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", "pipe:0", "-vn", "-ac", "1",
             "-ar", "44100", "-b:a", "96k", "-f", "mp3", "pipe:1"],
            input=data, check=True, capture_output=True, timeout=45,
        )
        if result.stdout:
            return result.stdout, "audio/mpeg", ".mp3"
    except (OSError, subprocess.SubprocessError):
        pass
    extension = voice_extension_for_mime(mime)
    if not extension:
        raise ValueError("Unsupported audio MIME type")
    return data, (mime or "").split(";", 1)[0].strip().lower(), extension


def cleanup_voice_uploads(directory: str | Path, retention_days: int, now: float | None = None) -> dict:
    """Delete only old app-generated voice files; zero retention disables cleanup."""
    if retention_days <= 0:
        return {"deleted_files": 0, "deleted_bytes": 0, "disabled": True}
    root = Path(directory)
    if not root.exists() or not root.is_dir():
        return {"deleted_files": 0, "deleted_bytes": 0, "disabled": False}
    cutoff = (time.time() if now is None else now) - retention_days * 86400
    allowed_extensions = set(VOICE_MIME_EXTENSIONS.values())
    deleted_files = 0
    deleted_bytes = 0
    for path in root.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        if not re.fullmatch(r"[0-9a-f]{32}\.[a-z0-9]+", path.name):
            continue
        if path.suffix.lower() not in allowed_extensions:
            continue
        try:
            stat = path.stat()
            if stat.st_mtime >= cutoff:
                continue
            path.unlink()
            deleted_files += 1
            deleted_bytes += stat.st_size
        except OSError:
            continue
    return {"deleted_files": deleted_files, "deleted_bytes": deleted_bytes, "disabled": False}
