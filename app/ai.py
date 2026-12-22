import httpx
from app.config import settings
async def answer(text):
 if not settings.ai_api_key:return None
 try:
  async with httpx.AsyncClient(timeout=20) as c:
   r=await c.post(settings.ai_base_url.rstrip("/")+"/chat/completions",headers={"Authorization":f"Bearer {settings.ai_api_key}"},json={"model":settings.ai_model,"messages":[{"role":"system","content":"You are a friendly, funny and respectful Instagram entertainment assistant. Reply concisely in the user language."},{"role":"user","content":text}],"temperature":0.8,"max_tokens":220})
   r.raise_for_status();return r.json()["choices"][0]["message"]["content"].strip()
 except (httpx.HTTPError,KeyError,IndexError,ValueError):return None
