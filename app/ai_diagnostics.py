"""Low-cost, live diagnostics for configured OpenAI-compatible providers.

The text check makes one tiny chat request. Image generation is a separate, explicitly
invoked test because it can create billable output.
"""
import base64
import io
import struct
import wave
import zlib
from urllib.parse import urlsplit

import httpx

from app.ai import build_chat_completion_payload, select_chat_model
from app.config import settings


def _is_reasoning_chat_model(model_id: str) -> bool:
    name = (model_id or "").casefold()
    return name.startswith(("gpt-6", "o1", "o3", "o4"))


def _provider_error(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        message = str(error.get("message") or "Provider request failed")[:350]
        code = str(error.get("code") or "")
        error_type = str(error.get("type") or "")
        extra = " · ".join(value for value in (error_type, code) if value)
        if extra:
            message += f" ({extra})"
    else:
        message = f"Provider returned HTTP {response.status_code}."
    if response.status_code == 401:
        return "API key rejected (HTTP 401). Create/check the API key and project permissions."
    if response.status_code == 403:
        return (
            "Provider denied this request (HTTP 403). Check project permissions, region and billing. "
            "For OpenAI GPT Image models, complete API Organization Verification if the model requires it."
        )
    if response.status_code == 404:
        return "Endpoint or model not found (HTTP 404). Check AI_BASE_URL and the selected model."
    if response.status_code == 429:
        return "Rate limit or quota/billing limit reached (HTTP 429). Check provider usage and billing."
    return message


def _base_url() -> str:
    value = (settings.ai_base_url or "").strip().rstrip("/")
    parsed = urlsplit(value)
    if parsed.scheme != "https" and not (
        parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1"}
    ):
        raise ValueError("AI_BASE_URL must use HTTPS (HTTP is allowed only for localhost).")
    if not parsed.netloc or parsed.username or parsed.password:
        raise ValueError("AI_BASE_URL is not a valid provider URL.")
    return value


def _select_diagnostic_model(model_ids: list[str]) -> str:
    configured = (settings.ai_model or "auto").strip()
    if configured.casefold() not in {"auto", "automatic"}:
        return configured
    usable = [
        item for item in model_ids
        if not any(marker in item.casefold() for marker in (
            "embedding", "moderation", "transcrib", "whisper", "tts", "speech",
            "realtime", "image", "audio", "dall-e",
        ))
    ]
    if not usable:
        return (settings.ai_fallback_model or "").strip()
    luna = [item for item in usable if item.casefold() == "gpt-6-luna"]
    if luna:
        return luna[0]
    small = [item for item in usable if any(marker in item.casefold() for marker in ("mini", "nano", "flash", "fast"))]
    return sorted(small or usable)[0]


async def verify_ai_chat_access() -> dict:
    if not settings.ai_api_key:
        return {
            "ok": False,
            "stage": "configuration",
            "message": "AI_API_KEY is empty. Add it to your hosting secret manager; do not paste it into chat.",
        }
    try:
        base = _base_url()
    except ValueError as exc:
        return {"ok": False, "stage": "configuration", "message": str(exc)}

    headers = {"Authorization": f"Bearer {settings.ai_api_key}"}
    timeout = httpx.Timeout(35, connect=10)
    models_status = None
    model_ids: list[str] = []
    model_list_note = ""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            try:
                models_response = await client.get(base + "/models", headers=headers)
                models_status = models_response.status_code
                if models_response.is_success:
                    payload = models_response.json()
                    model_ids = [
                        str(item.get("id")) for item in payload.get("data", [])
                        if isinstance(item, dict) and item.get("id")
                    ][:100]
                else:
                    model_list_note = _provider_error(models_response)
            except (httpx.HTTPError, ValueError, TypeError):
                model_list_note = "The model-list endpoint was unavailable; the chat test will still be attempted."

            selected_model = _select_diagnostic_model(model_ids)
            if not selected_model:
                return {
                    "ok": False,
                    "stage": "model_selection",
                    "message": "No chat model could be selected. Set AI_MODEL to a model ID enabled for this API project.",
                    "models_endpoint_status": models_status,
                    "available_models": model_ids[:25],
                    "model_list_note": model_list_note,
                }

            test_body = {
                "model": selected_model,
                "messages": [
                    {"role": "system", "content": "This is a connectivity test. Reply with exactly: READY"},
                    {"role": "user", "content": "Connection check."},
                ],
            }
            if _is_reasoning_chat_model(selected_model):
                test_body.update({"reasoning_effort": "none", "max_completion_tokens": 12})
            else:
                test_body.update({"max_tokens": 12, "temperature": 0})
            response = await client.post(
                base + "/chat/completions",
                headers=headers,
                json=test_body,
            )
            if not response.is_success:
                return {
                    "ok": False,
                    "stage": "chat_completion",
                    "model": selected_model,
                    "message": _provider_error(response),
                    "http_status": response.status_code,
                    "request_id": response.headers.get("x-request-id", ""),
                    "models_endpoint_status": models_status,
                    "available_models": model_ids[:25],
                    "model_list_note": model_list_note,
                }
            payload = response.json()
            choices = payload.get("choices") or []
            if not choices:
                return {
                    "ok": False,
                    "stage": "chat_completion",
                    "model": selected_model,
                    "message": "The provider accepted the request but returned no chat choices.",
                    "request_id": response.headers.get("x-request-id", ""),
                }
            usage = payload.get("usage") or {}
            return {
                "ok": True,
                "stage": "complete",
                "provider_host": urlsplit(base).hostname,
                "model": selected_model,
                "message": "Live chat-completions request succeeded. The API key is valid for this endpoint and model.",
                "http_status": response.status_code,
                "request_id": response.headers.get("x-request-id", ""),
                "prompt_tokens": usage.get("prompt_tokens"),
                "completion_tokens": usage.get("completion_tokens"),
                "models_endpoint_status": models_status,
                "available_models": model_ids[:25],
                "model_list_note": model_list_note,
            }
    except httpx.TimeoutException:
        return {"ok": False, "stage": "network", "message": "AI provider request timed out. Check provider status and outbound network access."}
    except httpx.HTTPError as exc:
        return {"ok": False, "stage": "network", "message": f"AI provider network request failed ({exc.__class__.__name__})."}
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "stage": "response", "message": "AI provider returned an unexpected response format."}



def _diagnostic_png(width: int = 512, height: int = 512) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    rows = []
    for y in range(height):
        row = bytearray([0])
        for x in range(width):
            row.extend((40 + (x * 3) % 180, 80 + (y * 2) % 150, 210 - (x + y) % 120))
        rows.append(bytes(row))
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )


def _diagnostic_silent_wav(duration_seconds: float = 1.0) -> bytes:
    sample_rate = 16000
    frames = max(1600, int(sample_rate * duration_seconds))
    output = io.BytesIO()
    with wave.open(output, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(sample_rate)
        audio.writeframes(b"\x00\x00" * frames)
    return output.getvalue()


async def verify_ai_image_generation_access() -> dict:
    if not settings.ai_api_key:
        return {"ok": False, "stage": "configuration", "message": "AI_API_KEY is not configured."}
    try:
        base = _base_url()
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10)) as client:
            response = await client.post(
                base + "/images/generations",
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                json={
                    "model": settings.ai_image_model,
                    "prompt": "A simple blue geometric flower on a plain white background.",
                    "size": "1024x1024",
                    "quality": "low",
                    "n": 1,
                    "output_format": "png",
                },
            )
            if not response.is_success:
                return {
                    "ok": False,
                    "stage": "image_generation",
                    "model": settings.ai_image_model,
                    "http_status": response.status_code,
                    "message": _provider_error(response),
                    "request_id": response.headers.get("x-request-id", ""),
                }
            payload = response.json()
            items = payload.get("data") or []
            encoded = items[0].get("b64_json") if items and isinstance(items[0], dict) else None
            if not encoded:
                return {
                    "ok": False,
                    "stage": "image_generation",
                    "model": settings.ai_image_model,
                    "message": "Provider accepted the request but returned no base64 image. This app's image gallery requires b64_json output.",
                    "request_id": response.headers.get("x-request-id", ""),
                }
            try:
                data = base64.b64decode(encoded, validate=True)
            except (ValueError, TypeError):
                return {"ok": False, "stage": "image_generation", "model": settings.ai_image_model, "message": "Provider returned invalid base64 image data."}
            if not data:
                return {"ok": False, "stage": "image_generation", "model": settings.ai_image_model, "message": "Provider returned an empty image."}
            if not (
                data.startswith(bytes.fromhex("89504e470d0a1a0a"))
                or data.startswith(bytes.fromhex("ffd8ff"))
                or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
            ):
                return {
                    "ok": False,
                    "stage": "image_generation",
                    "model": settings.ai_image_model,
                    "message": "Provider returned base64 data, but its bytes are not a recognised PNG, JPEG or WebP image.",
                }
            return {
                "ok": True,
                "stage": "complete",
                "model": settings.ai_image_model,
                "message": f"Live image-generation request succeeded ({len(data)} output bytes).",
                "output_bytes": len(data),
                "request_id": response.headers.get("x-request-id", ""),
            }
    except httpx.TimeoutException:
        return {"ok": False, "stage": "network", "message": "Image provider request timed out."}
    except httpx.HTTPError as exc:
        return {"ok": False, "stage": "network", "message": f"Image provider network request failed ({exc.__class__.__name__})."}
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "stage": "response", "message": "Image provider returned an unexpected response format."}



async def verify_ai_vision_and_transcription_access() -> dict:
    """Verify the two multimodal paths used for inbound Instagram media."""
    if not settings.ai_api_key:
        return {"ok": False, "stage": "configuration", "message": "AI_API_KEY is not configured."}
    try:
        base = _base_url()
        headers = {"Authorization": f"Bearer {settings.ai_api_key}"}
        steps = {}
        async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as client:
            png = _diagnostic_png()
            encoded = base64.b64encode(png).decode("ascii")
            messages = [
                {"role": "system", "content": "This is a capability test. Briefly describe the geometric colours in the attached image."},
                {"role": "user", "content": [
                    {"type": "text", "text": "Describe the simple test image in one short sentence."},
                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + encoded}},
                ]},
            ]
            model = await select_chat_model(client, "Describe the simple test image.")
            try:
                body = build_chat_completion_payload(model, messages, 80)
                response = await client.post(base + "/chat/completions", headers=headers, json=body)
                if response.is_success:
                    payload = response.json()
                    choices = payload.get("choices") or []
                    content = choices[0].get("message", {}).get("content") if choices else None
                    ok = isinstance(content, str) and bool(content.strip())
                    steps["vision"] = {
                        "ok": ok,
                        "model": model,
                        "http_status": response.status_code,
                        "message": "Live image-understanding request succeeded." if ok else "Provider returned no image-understanding text.",
                        "request_id": response.headers.get("x-request-id", ""),
                    }
                else:
                    steps["vision"] = {
                        "ok": False, "model": model, "http_status": response.status_code,
                        "message": _provider_error(response),
                        "request_id": response.headers.get("x-request-id", ""),
                    }
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                steps["vision"] = {"ok": False, "model": model, "message": "Image-understanding request failed or returned an invalid response."}

            wav_data = _diagnostic_silent_wav()
            try:
                response = await client.post(
                    base + "/audio/transcriptions",
                    headers=headers,
                    data={"model": settings.ai_transcription_model},
                    files={"file": ("diagnostic-silence.wav", wav_data, "audio/wav")},
                )
                if response.is_success:
                    payload = response.json()
                    transcription = payload.get("text", "") if isinstance(payload, dict) else ""
                    steps["transcription"] = {
                        "ok": isinstance(transcription, str),
                        "model": settings.ai_transcription_model,
                        "http_status": response.status_code,
                        "message": "Live transcription endpoint accepted a valid WAV test file.",
                        "transcript_characters": len(transcription) if isinstance(transcription, str) else 0,
                        "request_id": response.headers.get("x-request-id", ""),
                    }
                else:
                    steps["transcription"] = {
                        "ok": False, "model": settings.ai_transcription_model,
                        "http_status": response.status_code, "message": _provider_error(response),
                        "request_id": response.headers.get("x-request-id", ""),
                    }
            except (httpx.HTTPError, ValueError, KeyError, TypeError):
                steps["transcription"] = {
                    "ok": False, "model": settings.ai_transcription_model,
                    "message": "Audio transcription request failed or returned an invalid response.",
                }

        ok = all(item.get("ok") is True for item in steps.values()) and len(steps) == 2
        return {
            "ok": ok,
            "stage": "complete" if ok else "partial",
            "message": "Live vision and audio-transcription checks completed." if ok else "One or more multimodal checks need attention.",
            "steps": steps,
        }
    except httpx.TimeoutException:
        return {"ok": False, "stage": "network", "message": "Multimodal provider request timed out."}
    except httpx.HTTPError as exc:
        return {"ok": False, "stage": "network", "message": f"Multimodal provider network request failed ({exc.__class__.__name__})."}
    except (ValueError, TypeError, KeyError):
        return {"ok": False, "stage": "response", "message": "Multimodal provider returned an unexpected response format."}


async def verify_ai_image_edit_access() -> dict:
    """Send one small PNG reference to the configured image-edit endpoint."""
    if not settings.ai_api_key:
        return {"ok": False, "stage": "configuration", "message": "AI_API_KEY is not configured."}
    try:
        base = _base_url()
        png = _diagnostic_png()
        async with httpx.AsyncClient(timeout=httpx.Timeout(180, connect=10)) as client:
            response = await client.post(
                base + "/images/edits",
                headers={"Authorization": f"Bearer {settings.ai_api_key}"},
                data={
                    "model": settings.ai_image_model,
                    "prompt": "Keep the simple geometric pattern, and change the background to pale lavender.",
                    "size": "1024x1024",
                    "quality": "low",
                    "output_format": "png",
                },
                files=[("image[]", ("diagnostic-reference.png", png, "image/png"))],
            )
            if not response.is_success:
                return {
                    "ok": False, "stage": "image_edit", "model": settings.ai_image_model,
                    "http_status": response.status_code, "message": _provider_error(response),
                    "request_id": response.headers.get("x-request-id", ""),
                }
            payload = response.json()
            items = payload.get("data") or []
            encoded = items[0].get("b64_json") if items and isinstance(items[0], dict) else None
            if not encoded:
                return {
                    "ok": False, "stage": "image_edit", "model": settings.ai_image_model,
                    "message": "Provider accepted the edit but returned no base64 image.",
                    "request_id": response.headers.get("x-request-id", ""),
                }
            image_data = base64.b64decode(encoded, validate=True)
            if not image_data.startswith(b"\x89PNG\r\n\x1a\n"):
                return {
                    "ok": False, "stage": "image_edit", "model": settings.ai_image_model,
                    "message": "Provider returned data that is not a valid PNG image.",
                    "request_id": response.headers.get("x-request-id", ""),
                }
            return {
                "ok": True, "stage": "complete", "model": settings.ai_image_model,
                "message": f"Live image-edit request succeeded ({len(image_data)} output bytes).",
                "output_bytes": len(image_data),
                "request_id": response.headers.get("x-request-id", ""),
            }
    except httpx.TimeoutException:
        return {"ok": False, "stage": "network", "message": "Image-edit request timed out."}
    except httpx.HTTPError as exc:
        return {"ok": False, "stage": "network", "message": f"Image-edit network request failed ({exc.__class__.__name__})."}
    except (ValueError, TypeError, KeyError):
        return {"ok": False, "stage": "response", "message": "Image-edit provider returned an unexpected response format."}
