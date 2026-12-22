import httpx
from app.config import settings

async def answer(text, history=None):
    if not settings.ai_api_key: return None
    messages=[{'role':'system','content':'You are JUST ENTERTAINMENT, a friendly, funny, respectful Instagram assistant. Match the user language (Roman Urdu, Urdu or English). Keep replies helpful and concise. Never claim to perform actions you cannot perform.'}]
    for item in (history or [])[-12:]:
        role='assistant' if item.get('role')=='assistant' else 'user'
        content=str(item.get('content',''))[:1500]
        if content: messages.append({'role':role,'content':content})
    messages.append({'role':'user','content':text[:1500]})
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            response=await client.post(settings.ai_base_url.rstrip('/')+'/chat/completions',headers={'Authorization':f'Bearer {settings.ai_api_key}'},json={'model':settings.ai_model,'messages':messages,'temperature':0.8,'max_tokens':350})
            response.raise_for_status()
            return response.json()['choices'][0]['message']['content'].strip()
    except (httpx.HTTPError,KeyError,IndexError,ValueError): return None