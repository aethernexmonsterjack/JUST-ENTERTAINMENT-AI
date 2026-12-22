import os
import tempfile
from urllib.parse import urlparse
import httpx
from app.config import settings

ALLOWED_SUFFIXES=(".fbcdn.net",".facebook.com",".fbsbx.com")

def safe_media_url(url):
    p=urlparse(url)
    host=p.hostname or ""
    return p.scheme=="https" and (host=="graph.facebook.com" or any(host.endswith(s) for s in ALLOWED_SUFFIXES))

async def download_media(url,limit=20*1024*1024):
    if not safe_media_url(url):
        raise ValueError("Untrusted media host")
    headers={"Authorization":f"Bearer {settings.meta_access_token}"} if "graph.facebook.com" in url else {}
    async with httpx.AsyncClient(timeout=30,follow_redirects=False) as client:
        response=await client.get(url,headers=headers)
        response.raise_for_status()
        data=response.content
        if len(data)>limit:
            raise ValueError("Media exceeds size limit")
        return data,response.headers.get("content-type","application/octet-stream")

async def inspect_image(data,mime):
    if not settings.ai_api_key:
        return "Image received. Configure AI_API_KEY for visual understanding."
    import base64
    encoded=base64.b64encode(data).decode()
    async with httpx.AsyncClient(timeout=40) as client:
        response=await client.post(
            settings.ai_base_url.rstrip("/")+"/chat/completions",
            headers={"Authorization":f"Bearer {settings.ai_api_key}"},
            json={"model":settings.ai_model,"messages":[
                {"role":"system","content":"Describe this Instagram image accurately and concisely. Mention visible text and notable objects. Do not infer sensitive traits."},
                {"role":"user","content":[{"type":"text","text":"Describe this image."},{"type":"image_url","image_url":{"url":f"data:{mime};base64,{encoded}"}}]}
            ],"max_tokens":250})
        response.raise_for_status()
        return response.json()["choices"][0]["message"]["content"].strip()

async def transcribe_audio(data,filename="voice.ogg"):
    if not settings.ai_api_key:
        return "Voice note received. Configure AI_API_KEY to enable transcription."
    async with httpx.AsyncClient(timeout=90) as client:
        response=await client.post(
            settings.ai_base_url.rstrip("/")+"/audio/transcriptions",
            headers={"Authorization":f"Bearer {settings.ai_api_key}"},
            data={"model":"whisper-1"},
            files={"file":(filename,data,"application/octet-stream")})
        response.raise_for_status()
        return response.json().get("text","").strip() or "No speech detected."

async def inspect_video(data):
    import subprocess
    with tempfile.TemporaryDirectory() as directory:
        source=os.path.join(directory,"clip.mp4")
        audio_path=os.path.join(directory,"audio.mp3")
        frame_path=os.path.join(directory,"frame.jpg")
        with open(source,"wb") as output:
            output.write(data)
        visual=""
        try:
            subprocess.run(["ffmpeg","-y","-ss","1","-i",source,"-frames:v","1","-q:v","4",frame_path],check=True,capture_output=True,timeout=35)
            with open(frame_path,"rb") as frame:
                visual=await inspect_image(frame.read(),"image/jpeg")
        except Exception:
            visual="Could not extract a preview frame."
        try:
            subprocess.run(["ffmpeg","-y","-i",source,"-vn","-t","90","-ac","1","-b:a","64k",audio_path],check=True,capture_output=True,timeout=35)
            with open(audio_path,"rb") as audio:
                transcript=await transcribe_audio(audio.read(),"video-audio.mp3")
        except Exception:
            transcript="Audio extraction/transcription unavailable."
        return "Video visual summary: "+visual+"\nVideo audio transcript: "+transcript
