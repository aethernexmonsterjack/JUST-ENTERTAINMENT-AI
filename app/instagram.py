import httpx
from app.config import settings
async def send_text(recipient,text):
 if not settings.meta_access_token or not settings.instagram_account_id:return False
 url=f"https://graph.facebook.com/{settings.meta_graph_version}/{settings.instagram_account_id}/messages"
 try:
  async with httpx.AsyncClient(timeout=15) as c:
   r=await c.post(url,params={"access_token":settings.meta_access_token},json={"recipient":{"id":recipient},"message":{"text":text}});return r.is_success
 except httpx.HTTPError:return False
