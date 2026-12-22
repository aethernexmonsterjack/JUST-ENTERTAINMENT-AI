import hashlib,hmac
from fastapi import FastAPI,Request,Depends,HTTPException,Form
from fastapi.responses import HTMLResponse,RedirectResponse,PlainTextResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import URLSafeTimedSerializer,BadSignature,SignatureExpired
from sqlalchemy.orm import Session
from sqlalchemy import select,func
from app.config import settings
from app.db import Base,engine,get_db
from app.models import Message,Setting,MediaAsset\nfrom app.media import download_media,inspect_image,transcribe_audio,inspect_video
from app.entertainment import reply as fun_reply
from app.ai import answer
from app.instagram import send_text
app=FastAPI(title=settings.app_name)
Base.metadata.create_all(bind=engine)
app.mount('/static',StaticFiles(directory='app/static'),name='static')
signer=URLSafeTimedSerializer(settings.secret_key,salt='je-admin')
def logged(req):
 try:return signer.loads(req.cookies.get('je_session',''),max_age=43200).get('u')==settings.admin_username
 except (BadSignature,SignatureExpired):return False
def admin(req):
 if not logged(req):raise HTTPException(401,'Admin login required')
def setting(db,k,d=''):
 x=db.get(Setting,k);return x.value if x else d
def save(db,k,v):
 x=db.get(Setting,k)
 if x:x.value=v
 else:db.add(Setting(key=k,value=v))
 db.commit()
def thread(db,user,limit=30):
 items=db.scalars(select(Message).where(Message.user_id==user).order_by(Message.id.desc()).limit(limit)).all()
 return list(reversed(items))
def ai_history(items):
 return [{'role':'assistant' if m.direction=='out' else 'user','content':m.text} for m in items]
async def make_reply(db,user,text):
 command=fun_reply(text)
 if command:return command
 return await answer(text,ai_history(thread(db,user,12))) or '😎 Main yahan hoon! /help likho ya apna sawal poochho.'
@app.get('/')
def root():return RedirectResponse('/admin')
@app.get('/health')
def health():return {'status':'ok'}
@app.get('/login',response_class=HTMLResponse)
def login_page():return "<html><head><link rel='stylesheet' href='/static/style.css'></head><body class='login'><form method='post' action='/login' class='login-card'><h1>JUST ENTERTAINMENT</h1><input name='username' placeholder='Username' required><input name='password' type='password' placeholder='Password' required><button>Sign in</button></form></body></html>"
@app.post('/login')
def login(username:str=Form(...),password:str=Form(...)):
 if username!=settings.admin_username or not hmac.compare_digest(password,settings.admin_password):return HTMLResponse('Invalid login',status_code=401)
 r=RedirectResponse('/admin',303);r.set_cookie('je_session',signer.dumps({'u':username}),httponly=True,secure=settings.environment=='production',samesite='lax',max_age=43200);return r
@app.post('/logout')
def logout():
 r=RedirectResponse('/login',303);r.delete_cookie('je_session');return r
@app.get('/admin',response_class=HTMLResponse)
def dashboard(req:Request):
 if not logged(req):return RedirectResponse('/login')
 return open('app/static/dashboard.html',encoding='utf8').read()
@app.get('/api/dashboard')
def stats(req:Request,db:Session=Depends(get_db)):
 admin(req)
 return {'total':db.scalar(select(func.count(Message.id))) or 0,'incoming':db.scalar(select(func.count(Message.id)).where(Message.direction=='in')) or 0,'bot_enabled':setting(db,'bot_enabled','true')=='true','human_takeover':setting(db,'human_takeover','false')=='true','ai_configured':bool(settings.ai_api_key),'instagram_configured':bool(settings.meta_access_token and settings.instagram_account_id)}
@app.post('/api/control')
def controls(p:dict,req:Request,db:Session=Depends(get_db)):
 admin(req)
 for k,v in p.items():
  if k not in ('bot_enabled','human_takeover'):raise HTTPException(400,'Unknown control')
  save(db,k,'true' if v else 'false')
 return {'ok':True}
@app.get('/api/threads')
def threads(req:Request,db:Session=Depends(get_db)):
 admin(req)
 rows=db.execute(select(Message.user_id,func.max(Message.id).label('last_id'),func.max(Message.created_at).label('last_time')).where(Message.user_id!='admin-test').group_by(Message.user_id).order_by(func.max(Message.id).desc()).limit(100)).all()
 result=[]
 for user,last_id,last_time in rows:
  last=db.get(Message,last_id)
  result.append({'user':user,'last_message':last.text[:180] if last else '', 'time':last_time.isoformat() if last_time else ''})
 return result
@app.get('/api/conversations/{user_id}')
def conversation(user_id:str,req:Request,db:Session=Depends(get_db)):
 admin(req)
 return [{'id':m.id,'user':m.user_id,'direction':m.direction,'text':m.text,'time':m.created_at.isoformat(),'handed_off':m.handed_off} for m in thread(db,user_id,100)]
@app.post('/api/conversations/{user_id}/reply')
async def manual_reply(user_id:str,p:dict,req:Request,db:Session=Depends(get_db)):
 admin(req)
 text=str(p.get('message','')).strip()[:1500]
 if not text:raise HTTPException(400,'Message required')
 if not settings.meta_access_token or not settings.instagram_account_id:raise HTTPException(503,'Instagram credentials are not configured')
 sent=await send_text(user_id,text)
 if not sent:raise HTTPException(502,'Meta did not accept the message. Check token, permissions and messaging window.')
 db.add(Message(user_id=user_id,direction='out',text=text,handed_off=False));db.commit()
 return {'ok':True}
@app.get('/api/conversations/{user_id}/media')
def conversation_media(user_id:str,req:Request,db:Session=Depends(get_db)):
 admin(req)
 rows=db.scalars(select(MediaAsset).where(MediaAsset.user_id==user_id).order_by(MediaAsset.id.desc()).limit(50)).all()
 return [{'id':m.id,'type':m.media_type,'url':m.media_url,'mime':m.mime_type,'analysis':m.analysis,'time':m.created_at.isoformat()} for m in reversed(rows)]
@app.get('/api/messages')
def messages(req:Request,db:Session=Depends(get_db)):
 admin(req);items=db.scalars(select(Message).order_by(Message.id.desc()).limit(100)).all()
 return [{'user':m.user_id,'direction':m.direction,'text':m.text[:400],'time':m.created_at.isoformat()} for m in items]
@app.post('/api/test-chat')
async def test(p:dict,req:Request,db:Session=Depends(get_db)):
 admin(req);t=str(p.get('message',''))[:1500].strip()
 if not t:raise HTTPException(400,'Message required')
 db.add(Message(user_id='admin-test',direction='in',text=t));db.commit()
 out=await make_reply(db,'admin-test',t)
 db.add(Message(user_id='admin-test',direction='out',text=out));db.commit()
 return {'reply':out}
@app.get('/webhooks/instagram')
def verify(req:Request):
 q=req.query_params
 if q.get('hub.mode')=='subscribe' and q.get('hub.verify_token')==settings.meta_verify_token:return PlainTextResponse(q.get('hub.challenge',''))
 raise HTTPException(403,'Webhook verification failed')
@app.post('/webhooks/instagram')
async def webhook(req:Request,db:Session=Depends(get_db)):
 raw=await req.body()
 if not settings.meta_app_secret:raise HTTPException(503,'META_APP_SECRET not configured')
 sig='sha256='+hmac.new(settings.meta_app_secret.encode(),raw,hashlib.sha256).hexdigest()
 if not hmac.compare_digest(sig,req.headers.get('x-hub-signature-256','')):raise HTTPException(403,'Invalid signature')
 body=await req.json()
 for entry in body.get('entry',[]):
  for event in entry.get('messaging',[]):
   sender=(event.get('sender') or {}).get('id');msg=event.get('message') or {}
   if not sender or msg.get('is_echo'):continue
   t=(msg.get('text') or '').strip()
   descriptions=[]
   attachments=list(msg.get('attachments') or [])
   story_ref=(msg.get('reply_to') or {}).get('story') or msg.get('story') or {}
   if story_ref.get('url') and not attachments: attachments.append({'type':'story_mention','payload':{'url':story_ref['url']}})
   for attachment in attachments:
    payload=attachment.get('payload') or {};url=payload.get('url') or payload.get('attachment_url')
    kind=(attachment.get('type') or 'file').lower()
    if not url: descriptions.append(kind+" attachment received; media URL unavailable from Meta.");continue
    try:
     data,mime=await download_media(url)
     if kind in ('image','story_mention'): analysis=await inspect_image(data,mime)
     elif kind in ('audio','voice'): analysis=await transcribe_audio(data,"instagram-voice.ogg")
     elif kind in ('video','reel'): analysis=await inspect_video(data)
     else: analysis="Attachment received ("+mime+"). Preview may be available."
     asset=MediaAsset(user_id=sender,media_type=kind,media_url=url,mime_type=mime,analysis=analysis)
     db.add(asset);db.commit()
     descriptions.append(kind.upper()+" analysis: "+analysis)
    except Exception as exc:
     descriptions.append(kind+" attachment received; automatic analysis unavailable: "+str(exc)[:180])
   if not t and not descriptions:continue
   incoming=t or "User sent media."
   if descriptions:incoming+="\\n"+"\\n".join(descriptions)
   db.add(Message(user_id=sender,direction='in',text=incoming));db.commit()
   if setting(db,'bot_enabled','true')=='true' and setting(db,'human_takeover','false')!='true':
    out=await make_reply(db,sender,incoming)
    sent=await send_text(sender,out)
    if sent:db.add(Message(user_id=sender,direction='out',text=out))
    else:db.add(Message(user_id=sender,direction='out',text=out,handed_off=True))
    db.commit()
 return {'status':'ok'}