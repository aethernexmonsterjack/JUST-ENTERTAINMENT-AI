import os, tempfile
from urllib.parse import urlparse
import httpx
from app.config import settings

ALLOWED_SUFFIXES=(".fbcdn.net",".facebook.com",".fbsbx.com")
def safe_media_url(url):
    p=urlparse(url)
    return p.scheme=="https" and (p.hostname=="graph.facebook.com" or any((p.hostname or "").endswith(s) for s in ALLOWED_SUFFIXES))
async def download_media(url, limit=20*1024*1024):
    if not safe_media_url(url): raise ValueError("Untrusted media host")
    async with httpx.AsyncClient(timeout=30,follow_redirects=False) as c:
        r=await c.get(url,headers={"Authorization":f"Bearer {settings.meta_access_token}"} if "graph.facebook.com" in url else {})
        r.raise_for_status()
        data=r.content
        if len(data)>limit: raise ValueError("Media exceeds size limit")
        return data,r.headers.get("content-type","application/octet-stream")
async def inspect_image(data,mime):
    if not settings.ai_api_key:return "Image received. Configure AI_API_KEY for visual understanding."
    import base64
    b64=base64.b64encode(data).decode()
    async with httpx.AsyncClient(timeout=40) as c:
        r=await c.post(settings.ai_base_url.rstrip("/")+"/chat/completions",headers={"Authorization":f"Bearer {settings.ai_api_key}"},json={"model":settings.ai_model,"messages":[{"role":"system","content":"Describe this Instagram image accurately and concisely. Mention visible text and notable objects. Do not infer sensitive traits."},{"role":"user","content":[{"type":"text","text":"Describe this image."},{"type":"image_url","image_url":{"url":f"data:{mime};base64,{b64}"}}]}],"max_tokens":250})
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"].strip()
async def transcribe_audio(data,filename="voice.ogg"):
    if not settings.ai_api_key:return "Voice note received. Configure AI_API_KEY to enable transcription."
    async with httpx.AsyncClient(timeout=90) as c:
        r=await c.post(settings.ai_base_url.rstrip("/")+"/audio/transcriptions",headers={"Authorization":f"Bearer {settings.ai_api_key}"},data={"model":"whisper-1"},files={"file":(filename,data,"application/octet-stream")})
        r.raise_for_status()
        return r.json().get("text","").strip() or "No speech detected."
async async def inspect_video(data):
    # Video is summarized from extracted audio when ffmpeg is available.
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        src=os.path.join(d,"clip.mp4");wav=os.path.join(d,"audio.mp3")
        with open(src,"wb") as f:f.write(data)
        frame=os.path.join(d,"frame.jpg")\n        try: subprocess.run(["ffmpeg","-y","-ss","1","-i",src,"-frames:v","1","-q:v","4",frame],check=True,capture_output=True,timeout=35)\n        except Exception: frame=""\n        visual=""\n        if frame and os.path.exists(frame):\n            with open(frame,"rb") as vf: visual=await inspect_image(vf.read(),"image/jpeg")\n        try: subprocess.run(["ffmpeg","-y","-i",src,"-vn","-t","90","-ac","1","-b:a","64k",wav],check=True,capture_output=True,timeout=35)
        except Exception:return "Video received. Video preview is available in the inbox; audio extraction needs ffmpeg. "+visual
        with open(wav,"rb") as f: audio=f.read()
        return "Video visual summary: "+visual+"\\nVideo audio transcript: "+(await transcribe_audio(audio,"video-audio.mp3"))
