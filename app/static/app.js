const $=id=>document.getElementById(id);
let activeUser=null;
let currentRole=null;
let quickReplies=[];
let allThreads=[];
let selectedContacts=new Set();
let selectedMessages=new Set();
const SAVED_INBOX_VIEWS_KEY='je_saved_inbox_views_v1';
let replyToMessage=null;
let messageCache=[];
let typingIdleTimer=null;
let typingRemoteTimer=null;
let typingRemoteActive=false;
let voiceRecorder=null;
let voiceStream=null;
let voiceChunks=[];
let voiceBlob=null;
let voiceTimer=null;

async function api(url,opts={}){
  const response=await fetch(url,{headers:{'Content-Type':'application/json'},...opts});
  if(!response.ok){
    let detail='HTTP '+response.status;
    try{const body=await response.json();detail=body.detail||detail;if(typeof detail!=='string')detail=JSON.stringify(detail)}catch{}
    throw Error(detail);
  }
  return response.json();
}
function safe(value){
  return String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
}
function time(value){try{return value?new Date(value).toLocaleString():''}catch{return ''}}
function mediaUrl(value){
  try{
    const url=new URL(value);
    const host=url.hostname.toLowerCase();
    const allowed=['facebook.com','fbcdn.net','fbsbx.com','cdninstagram.com'];
    return url.protocol==='https:'&&allowed.some(domain=>host===domain||host.endsWith('.'+domain))?url.href:'';
  }catch{return ''}
}
function showError(error){alert(error?.message||String(error))}
async function load(){
  try{
    const data=await api('/api/dashboard');
    $('total').textContent=data.total;
    $('incoming').textContent=data.incoming;
    $('contacts').textContent=data.contacts;
    $('media-count').textContent=data.media;
    $('ai').textContent=data.ai_configured?'Connected':'Built-in only';
    $('ig').textContent=data.instagram_configured?'Configured':'Setup needed';
    $('bot').checked=data.bot_enabled;
    $('human').checked=data.human_takeover;
    renderControlStatus(data);
    const messages=await api('/api/messages');
    $('rows').innerHTML=messages.map(item=>'<tr><td>'+safe(item.user)+'</td><td>'+safe(item.direction)+'</td><td>'+safe(item.text)+'</td><td>'+safe(time(item.time))+'</td></tr>').join('');
    await Promise.all([loadThreads(),loadSetup(),loadQuickReplies(),loadFaqs(),loadActivity(),loadPublishing(),loadChatStyle(),loadFollowUps(),loadAdminConsole(),loadGeneratedImages(),loadSafepayBilling()]);
  }catch(error){console.error(error)}
}

async function loadAdminConsole(){
  const panel=$('admin-console');
  try{
    const me=await api('/api/me');
    const label=me.username+' · '+String(me.role).toUpperCase();
    currentRole=me.role;
    const diagnostics=$('integration-diagnostics');
    if(diagnostics)diagnostics.hidden=!['owner','admin'].includes(me.role);
    const queuePanel=$('webhook-queue-panel');
    if(queuePanel)queuePanel.hidden=me.role!=='owner';
    $('current-admin-label').textContent=label;
    $('current-admin-label-top').textContent=label;
    if(me.role!=='owner'){panel.hidden=true;return}
    panel.hidden=false;
    await Promise.all([loadWebhookQueue(),loadPublishing()]);
    const rows=await api('/api/admin-users');
    $('admin-user-list').innerHTML=rows.length?rows.map(item=>'<div class="admin-user-row"><div class="admin-user-meta"><strong>'+safe(item.username)+'</strong><small>'+safe(item.role.toUpperCase())+' · created '+safe(time(item.created_at))+'</small><small>'+(item.last_login_at?'Last login '+safe(time(item.last_login_at)):'Never signed in')+'</small></div><select data-admin-role="'+item.id+'" aria-label="Role for '+safe(item.username)+'"><option value="admin" '+(item.role==='admin'?'selected':'')+'>Admin</option><option value="operator" '+(item.role==='operator'?'selected':'')+'>Operator</option><option value="viewer" '+(item.role==='viewer'?'selected':'')+'>Viewer</option></select><label class="admin-active"><input type="checkbox" data-admin-active="'+item.id+'" '+(item.is_active?'checked':'')+'> Active</label><input type="password" data-admin-password="'+item.id+'" placeholder="New password (optional)" minlength="12" maxlength="128" autocomplete="new-password"><button type="button" class="secondary" data-admin-save="'+item.id+'">Save</button><button type="button" class="danger" data-admin-delete="'+item.id+'">Delete</button></div>').join(''):'<p class="muted">No additional admin accounts created yet.</p>';
    $('admin-user-list').querySelectorAll('[data-admin-save]').forEach(button=>button.onclick=async()=>{
      const id=button.dataset.adminSave;
      const role=$('admin-user-list').querySelector('[data-admin-role="'+id+'"]').value;
      const is_active=$('admin-user-list').querySelector('[data-admin-active="'+id+'"]').checked;
      const password=$('admin-user-list').querySelector('[data-admin-password="'+id+'"]').value;
      button.disabled=true;
      try{await api('/api/admin-users/'+id,{method:'PUT',body:JSON.stringify({role,is_active,...(password?{password}:{})})});alert('Admin account updated. Existing sessions for this account were revoked.');await loadAdminConsole()}
      catch(error){showError(error)}
      finally{button.disabled=false}
    });
    $('admin-user-list').querySelectorAll('[data-admin-delete]').forEach(button=>button.onclick=async()=>{
      if(!confirm('Delete this admin account? Their active sessions will stop working.'))return;
      button.disabled=true;
      try{await api('/api/admin-users/'+button.dataset.adminDelete,{method:'DELETE'});await loadAdminConsole()}
      catch(error){showError(error)}
      finally{button.disabled=false}
    });
  }catch(error){if(panel)panel.hidden=true;console.warn('Admin console unavailable',error)}
}
$('admin-user-form').onsubmit=async event=>{
  event.preventDefault();
  const button=$('admin-user-form').querySelector('button');button.disabled=true;
  try{
    await api('/api/admin-users',{method:'POST',body:JSON.stringify({username:$('new-admin-username').value.trim(),password:$('new-admin-password').value,role:$('new-admin-role').value})});
    $('admin-user-form').reset();await loadAdminConsole();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};


$('own-password-form').onsubmit=async event=>{
  event.preventDefault();
  const current=$('own-current-password').value;
  const next=$('own-new-password').value;
  const confirmPassword=$('own-confirm-password').value;
  const status=$('own-password-status');
  if(next!==confirmPassword){status.textContent='New password confirmation does not match.';return}
  if(next.length<12){status.textContent='New password must contain at least 12 characters.';return}
  const button=$('own-password-form').querySelector('button');
  button.disabled=true;status.textContent='Updating password…';
  try{
    const result=await api('/api/me/password',{method:'POST',body:JSON.stringify({current_password:current,new_password:next})});
    $('own-password-form').reset();
    status.textContent=result.message||'Password changed.';
  }catch(error){status.textContent=error.message}
  finally{button.disabled=false}
};


async function loadWebhookQueue(){
  const panel=$('webhook-queue-panel'),box=$('webhook-queue-result');
  if(!panel||panel.hidden||currentRole!=='owner'||!box)return;
  box.innerHTML='<p class="muted">Loading durable queue status…</p>';
  try{
    const data=await api('/api/webhooks/instagram/queue');
    const counts=Object.entries(data.counts||{}).map(([status,count])=>(
      '<span class="pill">'+safe(status)+': '+safe(count)+'</span>'
    )).join(' ');
    const failed=(data.failed||[]).map(item=>(
      '<div class="diagnostic-row"><div><strong>Failed event · '+safe(item.event_id)+'</strong>'+
      '<p>User: '+safe(item.user_id)+' · Attempts: '+safe(item.attempts)+'</p>'+
      '<p>'+safe(item.last_error)+'</p>'+
      '<small>'+safe(time(item.received_at))+'</small></div>'+
      '<button type="button" class="secondary" data-retry-webhook="'+safe(item.event_id)+'">Retry event</button></div>'
    )).join('');
    box.innerHTML='<p>'+counts+'</p>'+
      '<p class="muted">Automatic attempts: '+safe(data.max_attempts)+' · lease: '+safe(data.lease_seconds)+' seconds</p>'+
      (failed||'<p class="muted">No failed webhook events.</p>');
    box.querySelectorAll('[data-retry-webhook]').forEach(button=>button.onclick=async()=>{
      const id=button.dataset.retryWebhook;
      if(!confirm('Retry this failed webhook event? Its inbound content will be reprocessed.'))return;
      button.disabled=true;
      try{
        await api('/api/webhooks/instagram/queue/'+encodeURIComponent(id)+'/retry',{method:'POST'});
        await loadWebhookQueue();
      }catch(error){showError(error);button.disabled=false}
    });
  }catch(error){box.textContent=error.message}
}

if($('webhook-queue-refresh'))$('webhook-queue-refresh').onclick=()=>loadWebhookQueue().catch(showError);

function diagnosticHtml(title, ok, details){
  const state=ok===true?'Passed':ok===false?'Needs attention':'Manual';
  const cls=ok===true?'ok':ok===false?'missing':'muted';
  return '<div class="diagnostic-row"><span class="'+cls+'">'+safe(state)+'</span><div><strong>'+safe(title)+'</strong><p>'+safe(details||'')+'</p></div></div>';
}
function renderMetaDiagnostics(data){
  const box=$('meta-diagnostics-result');
  const rows=[];
  for(const [name,item] of Object.entries(data.checks||{})){
    rows.push(diagnosticHtml(name.replaceAll('_',' '),item.ok,item.details));
  }
  const groups=Object.entries(data.permission_groups||{});
  const permissionRows=groups.map(([name,item])=>{
    const summary='Granted: '+(item.granted||[]).join(', ')+' · Missing: '+(item.missing||[]).join(', ');
    return diagnosticHtml('Permission group · '+name.replaceAll('_',' '),item.ok,summary);
  });
  const pages=(data.pages||[]).map(page=>diagnosticHtml(
    'Page · '+(page.name||page.id),true,
    'Page ID: '+page.id+' · Instagram: '+(page.instagram_username?'@'+page.instagram_username:page.instagram_account_id||'not linked')+' · Tasks: '+(page.tasks||[]).join(', ')
  ));
  const warnings=(data.warnings||[]).map(x=>'<li>'+safe(x)+'</li>').join('');
  const manual=(data.manual_review||[]).map(x=>'<li>'+safe(x)+'</li>').join('');
  box.innerHTML='<p><strong>Integration:</strong> '+safe(data.integration||'Meta')+' · '+safe(data.graph_host||'')+' / '+safe(data.graph_version||'')+'</p>'+
    '<p><strong>Token source:</strong> '+safe(data.token_source||'not configured')+'</p>'+
    rows.join('')+permissionRows.join('')+pages.join('')+
    (warnings?'<h4>Warnings</h4><ul>'+warnings+'</ul>':'')+
    (manual?'<h4>Manual Meta dashboard actions</h4><ul>'+manual+'</ul>':'')+
    (data.summary?'<p><strong>Summary:</strong> '+safe(data.summary.passed)+' passed · '+safe(data.summary.failed)+' failed · '+safe(data.summary.manual)+' manual</p>':'');
}
function renderAiDiagnostics(data){
  const box=$('ai-diagnostics-result');
  const fields=[diagnosticHtml('Diagnostic result',data.ok,data.message||data.stage||'No result returned')];
  if(data.model)fields.push(diagnosticHtml('Selected model',data.ok===true?true:data.ok===false?false:null,data.model));
  if(data.provider_host)fields.push(diagnosticHtml('Provider host',true,data.provider_host));
  if(data.http_status)fields.push(diagnosticHtml('HTTP response',data.ok,data.http_status+' · request ID '+(data.request_id||'not supplied')));
  if(data.models_endpoint_status)fields.push(diagnosticHtml('Models endpoint',data.models_endpoint_status>=200&&data.models_endpoint_status<300,data.models_endpoint_status+' · '+(data.available_models||[]).slice(0,12).join(', ')));
  if(data.model_list_note)fields.push(diagnosticHtml('Model list note',null,data.model_list_note));
  if(data.prompt_tokens!==undefined||data.completion_tokens!==undefined)fields.push(diagnosticHtml('Usage',true,'Prompt tokens: '+(data.prompt_tokens??'n/a')+' · completion tokens: '+(data.completion_tokens??'n/a')));
  if(data.output_bytes)fields.push(diagnosticHtml('Image output',true,data.output_bytes+' bytes'));
  if(data.steps){
    for(const [name,step] of Object.entries(data.steps)){
      fields.push(diagnosticHtml(name.replaceAll('_',' '),step.ok,[
        step.message||'',
        step.model?'Model: '+step.model:'',
        step.http_status?'HTTP '+step.http_status:'',
        step.request_id?'Request ID: '+step.request_id:'',
        step.transcript_characters!==undefined?'Transcript chars: '+step.transcript_characters:'',
      ].filter(Boolean).join(' · ')));
    }
  }
  box.innerHTML=fields.join('');
}
$('meta-diagnostics-run').onclick=async()=>{
  const button=$('meta-diagnostics-run');button.disabled=true;button.textContent='Checking Meta…';
  $('meta-diagnostics-result').innerHTML='<p class="muted">Calling Meta Graph API in read-only mode…</p>';
  try{renderMetaDiagnostics(await api('/api/diagnostics/meta/check',{method:'POST',body:'{}'}))}
  catch(error){$('meta-diagnostics-result').textContent=error.message}
  finally{button.disabled=false;button.textContent='Check Meta connection'}
};
$('ai-diagnostics-run').onclick=async()=>{
  const button=$('ai-diagnostics-run');button.disabled=true;button.textContent='Testing live API…';
  $('ai-diagnostics-result').innerHTML='<p class="muted">Checking API key, model discovery and one short chat response…</p>';
  try{renderAiDiagnostics(await api('/api/diagnostics/ai/check',{method:'POST',body:'{}'}))}
  catch(error){$('ai-diagnostics-result').textContent=error.message}
  finally{button.disabled=false;button.textContent='Verify AI text API'}
};
$('ai-image-diagnostics-run').onclick=async()=>{
  if(!confirm('This sends one low-quality 1024×1024 image-generation request. Your provider may charge for it. Continue?'))return;
  const button=$('ai-image-diagnostics-run');button.disabled=true;button.textContent='Testing image model…';
  $('ai-diagnostics-result').innerHTML='<p class="muted">Sending a real image-generation test request…</p>';
  try{renderAiDiagnostics(await api('/api/diagnostics/ai/image-check',{method:'POST',body:JSON.stringify({confirm_cost:true})}))}
  catch(error){$('ai-diagnostics-result').textContent=error.message}
  finally{button.disabled=false;button.textContent='Test image model (billable)'}
};
$('ai-media-diagnostics-run').onclick=async()=>{
  if(!confirm('This submits a small test image to the vision model and a 1-second silent WAV to the transcription endpoint. Provider usage may be billed. Continue?'))return;
  const button=$('ai-media-diagnostics-run');button.disabled=true;button.textContent='Testing vision + audio…';
  $('ai-diagnostics-result').innerHTML='<p class="muted">Testing image understanding and audio transcription endpoints…</p>';
  try{renderAiDiagnostics(await api('/api/diagnostics/ai/media-check',{method:'POST',body:JSON.stringify({confirm_cost:true})}))}
  catch(error){$('ai-diagnostics-result').textContent=error.message}
  finally{button.disabled=false;button.textContent='Test vision + transcription (billable)'}
};
$('ai-image-edit-diagnostics-run').onclick=async()=>{
  if(!confirm('This sends one small generated reference PNG to the configured image-edit endpoint. It can create a 1024×1024 output and may incur a provider charge. Continue?'))return;
  const button=$('ai-image-edit-diagnostics-run');button.disabled=true;button.textContent='Testing image edit…';
  $('ai-diagnostics-result').innerHTML='<p class="muted">Sending a reference image and edit prompt to the image-edit endpoint…</p>';
  try{renderAiDiagnostics(await api('/api/diagnostics/ai/image-edit-check',{method:'POST',body:JSON.stringify({confirm_cost:true})}))}
  catch(error){$('ai-diagnostics-result').textContent=error.message}
  finally{button.disabled=false;button.textContent='Test image editing (billable)'}
};


async function loadSafepayBilling(){
  const panel=$('billing-console');
  if(!panel)return;
  try{
    const status=await api('/api/billing/status');
    panel.hidden=false;
    $('billing-ready').textContent=status.configured?'Checkout ready':'Setup required';
    $('billing-ready').classList.toggle('is-ready',status.configured);
    $('billing-ready').classList.toggle('is-incomplete',!status.configured);
    $('billing-environment').textContent='Environment: '+String(status.environment||'unknown').toUpperCase();
    $('billing-webhook-events').textContent='Webhook events: '+status.webhook_events;
    $('billing-webhook-pending').textContent='Pending events: '+status.pending_webhooks;
    $('billing-webhook-failures').textContent='Failed events: '+status.failed_webhooks;
    $('billing-webhook-url').textContent='Safepay webhook URL: '+status.webhook_url;
    const failedBox=$('billing-webhook-failed-list');
    const failedItems=status.failed_webhook_items||[];
    failedBox.innerHTML=failedItems.length?failedItems.map(item=>(
      '<div class="diagnostic-row"><div><strong>'+safe(item.event_type)+' · '+safe(item.event_id)+'</strong>'+
      '<p>Attempts: '+safe(item.attempts)+' · '+safe(time(item.received_at))+'</p>'+
      '<p>'+safe(item.last_error)+'</p></div>'+
      '<button type="button" class="secondary" data-retry-safepay="'+safe(item.event_id)+'">Retry event</button></div>'
    )).join(''):'<p class="muted">No failed Safepay webhook events.</p>';
    failedBox.querySelectorAll('[data-retry-safepay]').forEach(button=>button.onclick=async()=>{
      const id=button.dataset.retrySafepay;
      if(!confirm('Retry this failed Safepay event? Subscription state changes only after verified event processing.'))return;
      button.disabled=true;
      try{
        await api('/api/billing/webhooks/'+encodeURIComponent(id)+'/retry',{method:'POST'});
        await loadSafepayBilling();
      }catch(error){showError(error);button.disabled=false}
    });
    const labels={
      secret_key:'Merchant secret',
      webhook_secret:'Webhook signing secret',
      plan_id:'Recurring plan ID',
      success_url:'Success callback URL',
      cancel_url:'Cancel callback URL',
      host:'Safepay HTTPS hosts'
    };
    $('billing-configuration').innerHTML=Object.entries(status.configuration).map(([key,ready])=>'<div class="billing-config-row"><span class="'+(ready?'ok':'missing')+'">'+(ready?'✓':'!')+'</span><span>'+safe(labels[key]||key)+'</span><small>'+(ready?'Configured':'Missing')+'</small></div>').join('');
    const latest=status.latest_subscription;
    $('billing-latest-subscription').innerHTML=latest
      ?'<article class="billing-subscription-card"><strong>Latest subscription · '+safe(String(latest.status).toUpperCase())+'</strong><p>'+safe(latest.email)+' · '+safe(latest.currency)+' '+safe((Number(latest.amount||0)/100).toFixed(2))+'</p><small>Reference: '+safe(latest.reference)+'</small><small>Safepay subscription: '+safe(latest.safepay_subscription_id||'Awaiting subscription.created')+'</small><small>Transaction: '+safe(latest.last_transaction_id||'Awaiting successful charge')+'</small><small>Updated: '+safe(time(latest.updated_at))+'</small></article>'
      :'<p class="muted">No subscription checkout has been created yet.</p>';
    if(!status.configured){
      $('billing-result').textContent='Checkout disabled until merchant key, webhook secret, plan ID and HTTPS callback URLs are configured.';
    }
  }catch(error){
    panel.hidden=true;
    console.warn('Billing panel unavailable',error);
  }
}
$('billing-checkout-form').onsubmit=async event=>{
  event.preventDefault();
  const button=$('billing-start-checkout');
  button.disabled=true;button.textContent='Preparing secure checkout…';
  try{
    const result=await api('/api/billing/checkout',{method:'POST',body:JSON.stringify({
      email:$('billing-customer-email').value.trim()
    })});
    $('billing-result').textContent='Checkout created for '+result.reference+'. You will be redirected to Safepay; final status will arrive by webhook.';
    window.location.assign(result.checkout_url);
  }catch(error){
    $('billing-result').textContent=error.message;
    await loadSafepayBilling();
  }finally{
    button.disabled=false;button.textContent='Open Safepay subscription checkout';
  }
};
$('billing-refresh').onclick=()=>loadSafepayBilling().catch(showError);

async function loadSetup(){
  const data=await api('/api/setup/checklist');
  $('webhook-url').textContent='Webhook URL: '+data.webhook_url;
  $('meta-app-urls').textContent='Meta App Dashboard URLs — Privacy: '+data.privacy_policy_url+' · Data deletion instructions: '+data.data_deletion_instructions_url+' · Data deletion callback: '+data.meta_data_deletion_callback_url;
  $('copy-webhook').onclick=()=>navigator.clipboard?.writeText(data.webhook_url).then(()=>alert('Webhook URL copied')).catch(()=>showError(new Error('Clipboard unavailable')));
  $('setup-items').innerHTML=data.items.map(item=>'<div class="check-item"><span class="'+(item.configured?'ok':'missing')+'">'+(item.configured?'✓':'!')+'</span><span>'+safe(item.label)+'</span><small>'+(item.configured?'Configured':'Needs setup')+'</small></div>').join('');
}
async function loadChatStyle(){
  try{
    const data=await api('/api/chat-style');
    $('chat-style').value=data.style||'long_flirty';
    const labels={
      long_flirty:'Long flirty replies enabled',dark_flirty:'Dark-romance teasing enabled',dark_rage:'Dark rage enabled',
      gojo_vibe:'Gojo-inspired playful confidence enabled',sukuna_vibe:'Sukuna-inspired dark royal aura enabled',
      denji_vibe:'Denji-inspired chaotic cheeky flirt enabled',sebastian_vibe:'Sebastian-inspired elegant charm enabled',
      dazai_vibe:'Dazai-inspired witty melancholy enabled',nanami_vibe:'Nanami-inspired calm maturity enabled',
      kaneki_vibe:'Kaneki-inspired gentle intensity enabled',roast:'Playful roasting enabled',
      sigma_aura:'Sigma aura enabled',mixed:'Mixed personality enabled',friendly:'Friendly replies enabled'
    };
    $('chat-style-status').textContent=labels[$('chat-style').value]||'Personality loaded';
  }catch(error){$('chat-style-status').textContent='Could not load chat personality'}
}
$('chat-style').onchange=async()=>{
  const select=$('chat-style');
  select.disabled=true;
  try{
    await api('/api/chat-style',{method:'POST',body:JSON.stringify({style:select.value})});
    await loadChatStyle();
  }catch(error){showError(error);await loadChatStyle()}
  finally{select.disabled=false}
};

async function searchArchive(query){
  const box=$('archive-results');
  const term=String(query||'').trim();
  if(term.length<2){box.textContent='Enter at least 2 characters to search the full archive.';return}
  box.innerHTML='<p class="muted">Searching full message history…</p>';
  try{
    const results=await api('/api/search?q='+encodeURIComponent(term)+'&limit=60');
    if(!results.length){box.innerHTML='<p class="muted">No archived messages matched.</p>';return}
    box.innerHTML='<div class="archive-result-heading">'+results.length+' matching messages</div>'+results.map(item=>
      '<button type="button" class="archive-result" data-archive-user="'+safe(item.user)+'"><strong>'+safe(item.display_name||item.user)+'</strong><span>'+safe(item.text.slice(0,220))+'</span><small>'+safe(item.direction)+' · '+safe(time(item.time))+'</small></button>'
    ).join('');
    box.querySelectorAll('[data-archive-user]').forEach(button=>button.onclick=()=>openThread(button.dataset.archiveUser));
  }catch(error){box.textContent='Archive search failed: '+error.message}
}
$('archive-search-form').onsubmit=event=>{event.preventDefault();searchArchive($('archive-query').value)};
$('backup-import-file').onchange=async event=>{
  const file=event.target.files?.[0];
  if(!file)return;
  if(file.size>10*1024*1024){showError(new Error('Backup must be 10 MB or smaller.'));event.target.value='';return}
  if(!confirm('Merge this backup into the current database? Existing messages are kept; imported scheduled posts will be paused.')){event.target.value='';return}
  try{
    const response=await fetch('/api/import',{method:'POST',headers:{'Content-Type':'application/json'},body:await file.text()});
    const data=await response.json();
    if(!response.ok)throw new Error(data.detail||'Backup import failed');
    alert('Backup merged successfully. '+JSON.stringify(data.imported)+' Scheduled posts imported as paused.');
    await load();
  }catch(error){showError(error)}
  finally{event.target.value=''}
};
$('archive-query').addEventListener('keydown',event=>{if(event.key==='Escape'){$('archive-query').value='';$('archive-results').innerHTML=''}});

async function loadGeneratedImages(){
  const box=$('generated-image-gallery');
  if(!box)return;
  try{
    const items=await api('/api/ai/images?limit=40');
    if(!items.length){box.innerHTML='<p class="muted">No saved generated images yet.</p>';return}
    box.innerHTML=items.map(item=>'<article class="generated-image-card"><img loading="lazy" src="'+safe(item.preview_url)+'" alt="Generated AI artwork"><p>'+safe(item.prompt.slice(0,220))+'</p><small>'+safe(time(item.created_at))+'</small><div class="generated-image-actions"><button type="button" class="secondary" data-image-copy="'+item.id+'">Copy public URL</button><button type="button" class="secondary" data-image-use="'+item.id+'">Use in post planner</button><button type="button" class="danger" data-image-delete="'+item.id+'">Delete</button></div></article>').join('');
    box.querySelectorAll('[data-image-copy]').forEach(button=>button.onclick=()=>copyGeneratedImage(Number(button.dataset.imageCopy)));
    box.querySelectorAll('[data-image-use]').forEach(button=>button.onclick=()=>useGeneratedImage(Number(button.dataset.imageUse)));
    box.querySelectorAll('[data-image-delete]').forEach(button=>button.onclick=()=>deleteGeneratedImage(Number(button.dataset.imageDelete)));
  }catch(error){box.innerHTML='<p class="error-text">'+safe(error.message)+'</p>'}
}

$('image-edit-form').onsubmit=async event=>{
  event.preventDefault();
  const file=$('image-edit-reference').files?.[0];
  if(!file){showError(new Error('Choose a PNG, JPEG or WebP reference image.'));return}
  if(file.size>20*1024*1024){showError(new Error('Reference image must be 20 MB or smaller.'));return}
  const button=$('image-edit-submit');button.disabled=true;button.textContent='Editing…';
  $('generated-image-gallery').innerHTML='<p class="muted">Sending reference image and edit instructions to the image provider…</p>';
  try{
    const form=new FormData();
    form.append('upload',file,file.name);
    form.append('prompt',$('image-edit-prompt').value.trim());
    form.append('size',$('image-generation-size').value);
    form.append('quality',$('image-generation-quality').value);
    form.append('output_format',$('image-generation-format').value);
    const response=await fetch('/api/ai/images/edit',{method:'POST',body:form});
    let result={};
    try{result=await response.json()}catch{}
    if(!response.ok)throw new Error(typeof result.detail==='string'?result.detail:'Image edit failed (HTTP '+response.status+').');
    $('image-edit-form').reset();
    await loadGeneratedImages();
    if(!result.public_url_available)alert('Edited image saved. Configure PUBLIC_BASE_URL with your public HTTPS origin before Instagram publishing.');
  }catch(error){$('generated-image-gallery').innerHTML='<p class="error-text">'+safe(error.message)+'</p>'}
  finally{button.disabled=false;button.textContent='Edit reference image'}
};

async function generatedImageInfo(id){
  const items=await api('/api/ai/images?limit=100');
  const item=items.find(row=>row.id===id);
  if(!item)throw new Error('Generated image not found.');
  return item;
}
async function copyGeneratedImage(id){
  try{
    const item=await generatedImageInfo(id);
    if(!item.public_url)throw new Error('Public HTTPS link is unavailable. Configure PUBLIC_BASE_URL on your host.');
    await navigator.clipboard.writeText(item.public_url);
    alert('Generated image URL copied.');
  }catch(error){showError(error)}
}
async function useGeneratedImage(id){
  try{
    const item=await generatedImageInfo(id);
    if(!item.public_url)throw new Error('Publishing requires a public HTTPS URL. Configure PUBLIC_BASE_URL on your host.');
    $('publish-type').value='IMAGE';$('publish-type').onchange();
    $('publish-url').value=item.public_url;
    $('publish-url').scrollIntoView({behavior:'smooth',block:'center'});
    alert('Image added to the post planner. Review and schedule before publishing.');
  }catch(error){showError(error)}
}
async function deleteGeneratedImage(id){
  if(!confirm('Permanently delete this generated image?'))return;
  try{await api('/api/ai/images/'+id,{method:'DELETE'});await loadGeneratedImages()}
  catch(error){showError(error)}
}
$('image-generation-form').onsubmit=async event=>{
  event.preventDefault();
  const button=$('image-generation-submit');button.disabled=true;button.textContent='Generating…';
  $('generated-image-gallery').innerHTML='<p class="muted">Request sent to the image provider…</p>';
  try{
    const result=await api('/api/ai/images/generate',{method:'POST',body:JSON.stringify({
      prompt:$('image-generation-prompt').value,size:$('image-generation-size').value,
      quality:$('image-generation-quality').value,output_format:$('image-generation-format').value,
      count:Number($('image-generation-count').value)
    })});
    await loadGeneratedImages();
    if(!result.public_urls_available)alert('Images are saved and previewable. Configure PUBLIC_BASE_URL with your public HTTPS origin before Instagram publishing.');
  }catch(error){$('generated-image-gallery').innerHTML='<p class="error-text">'+safe(error.message)+'</p>'}
  finally{button.disabled=false;button.textContent='Generate images'}
};

async function loadThreads(){
  const threads=await api('/api/threads');
  allThreads=threads;
  const query=($('thread-search')?.value||'').trim().toLocaleLowerCase();
  const visible=threads.filter(item=>[item.user,item.display_name,item.last_message].some(value=>String(value||'').toLocaleLowerCase().includes(query)));
  const statusFilter=$('bulk-contact-filter')?.value||'all';
  const filtered=visible.filter(item=>statusFilter==='all'||(statusFilter==='unread'&&item.unread_count>0)||(statusFilter==='blocked'&&item.blocked)||(statusFilter==='opted_out'&&item.opted_out)||(statusFilter==='bot_off'&&item.bot_enabled===false)||(statusFilter==='tagged'&&!!String(item.tags||'').trim())||(statusFilter==='high_priority'&&['high','urgent'].includes(item.priority))||(statusFilter==='urgent'&&item.priority==='urgent')||(statusFilter==='snoozed'&&!!item.snoozed_until&&new Date(item.snoozed_until)>new Date())||(statusFilter==='follow_up_due'&&!!item.follow_up_at&&new Date(item.follow_up_at)<=new Date())||(statusFilter==='follow_up_overdue'&&!!item.follow_up_at&&new Date(item.follow_up_at)<new Date(Date.now()-24*60*60*1000)));
  $('threads').innerHTML=filtered.length?filtered.map(item=>'<div class="thread-entry"><label class="thread-select" title="Select '+safe(item.display_name||item.user)+'"><input type="checkbox" data-select-contact="'+safe(item.user)+'" '+(selectedContacts.has(item.user)?'checked':'')+' aria-label="Select contact"></label><button class="thread-item '+(activeUser===item.user?'selected':'')+'" data-user="'+safe(item.user)+'"><strong>'+safe(item.display_name||item.user)+'</strong><span>'+safe(item.last_message)+'</span><small>'+safe(time(item.time))+(item.unread_count?' · '+item.unread_count+' unread':'')+(item.blocked?' · blocked':item.opted_out?' · opted out':'')+(item.bot_enabled===false?' · bot off':'')+(item.priority&&item.priority!=='normal'?' · '+item.priority.toUpperCase():'')+(item.snoozed_until&&new Date(item.snoozed_until)>new Date()?' · snoozed':'')+(item.follow_up_at?' · follow-up '+time(item.follow_up_at):'')+'</small></button></div>').join(''):'<p class="muted">No conversations match this filter.</p>';
  document.querySelectorAll('[data-user]').forEach(button=>button.onclick=()=>openThread(button.dataset.user));
  document.querySelectorAll('[data-select-contact]').forEach(input=>input.onchange=()=>{
    const id=input.dataset.selectContact;
    if(input.checked&&selectedContacts.size>=100){input.checked=false;showError(new Error('Select up to 100 contacts per batch.'));return}
    if(input.checked)selectedContacts.add(id);else selectedContacts.delete(id);
    updateBulkContactCount();
  });
  updateBulkContactCount();
}
async function openThread(user){
  if(activeUser!==user){selectedMessages.clear();updateBulkMessageCount()}
  activeUser=user;
  $('thread-title').textContent='Conversation · '+user;
  $('message-search').disabled=false;$('message-filter').disabled=false;$('thread-refresh').disabled=false;
  ['reply-text','reply-send','attachment-url','attachment-send','voice-record','emoji-toggle','sticker-toggle','sticker-url','sticker-url-send','contact-name','contact-tags','contact-note','contact-priority','contact-follow-up','contact-snooze-day','contact-unsnooze','contact-bot-enabled','contact-auto-reactions','contact-blocked','contact-optout','contact-delay-enabled','contact-delay-min','contact-delay-max','contact-memory','contact-chat-style','save-contact','delete-contact-data'].forEach(id=>$(id).disabled=false);
  await Promise.all([loadThread(),loadContact()]);
  try{await api('/api/conversations/'+encodeURIComponent(user)+'/read',{method:'POST'});}catch(error){console.warn('Could not mark conversation read',error)}
  await loadThreads();
}
const REACTION_GROUPS = {
  "❤️ Love": ["❤️","🧡","💛","💚","💙","💜","🖤","🤍","🤎","💔","❣️","💕","💞","💓","💗","💖","💘","💝"],
  "😀 Faces": ["😀","😃","😄","😁","😆","😅","🤣","😂","🙂","🙃","😉","😊","😇","🥰","😍","🤩","😘","😗","☺️","😚","😙","🥲","😋","😛","😜","🤪","😝","🤑","🤗","🤭","🫢","🫣","🤫","🤔","🫡","🤐","🤨","😐","😑","😶","🫥","😏","😒","🙄","😬","😮","😯","😲","😳","🥺","🥹","😦","😧","😨","😰","😥","😢","😭","😱","😖","😣","😞","😓","😩","😫","🥱","😤","😡","😠","🤬","😈","👿","💀","☠️","🤡","👻","👽","🤖","💩"],
  "🙌 Gestures": ["👍","👎","👏","🙌","🫶","🤝","🙏","💪","🫰","🤌","✌️","🤞","🫵","👀","💅"],
  "✨ Vibes": ["🔥","💯","✨","⭐","🌟","💫","⚡","🌈","☀️","🌙","🌹","🌷","🪷","🍀","🎀","🎉","🎊","🥳","🏆","💐","🍿","☕","🍓","🍒","🧸","🦋","🫧","🪩","🚀","💸","💍","🫀","🧿","🕊️","🪦","🚩","🥵","💋","💦","🌶️","❤️‍🔥","🫦","😮‍💨","🥂","🍷","👄","🍌","⛓️","🩸","🥀","🌑","🦇","🔪","🌒","🌙","🕯️","🍑","👙","🩲","🧤","💄"]
};
function renderReactionPickers(){
  document.querySelectorAll('[data-reaction-open]').forEach(open=>{
    open.onclick=()=>{
      const id=open.dataset.reactionOpen;
      const panel=document.querySelector('[data-reaction-picker="'+id+'"]');
      if(!panel)return;
      panel.hidden=!panel.hidden;
      if(panel.dataset.ready)return;
      panel.innerHTML=Object.entries(REACTION_GROUPS).map(([name,emojis])=>'<div class="reaction-group"><small>'+safe(name)+'</small><div class="reaction-grid">'+emojis.map(emoji=>'<button type="button" data-react-message="'+id+'" data-emoji="'+emoji+'" aria-label="React '+emoji+'">'+emoji+'</button>').join('')+'</div></div>').join('');
      panel.dataset.ready='1';
      panel.querySelectorAll('[data-react-message]').forEach(button=>button.onclick=()=>sendMessageReaction(button));
    };
  });
}
async function sendMessageReaction(button){
  const item=messageCache.find(x=>x.id===Number(button.dataset.reactMessage));if(!item)return;
  button.disabled=true;
  try{
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/messages/'+item.id+'/reaction',{method:'POST',body:JSON.stringify({emoji:button.dataset.emoji||null})});
    item.reaction=button.dataset.emoji||'';await loadThread();
  }catch(error){showError(error);button.disabled=false}
}
async function loadThread(){
  if(!activeUser)return;
  try{
    const [messages]=await Promise.all([api('/api/conversations/'+encodeURIComponent(activeUser)),loadMedia()]);
    messageCache=messages;
    const query=($('message-search').value||'').trim().toLocaleLowerCase();
    const filter=$('message-filter')?.value||'all';
    const visible=messages.filter(item=>(!query||String(item.text||'').toLocaleLowerCase().includes(query))&&(filter==='all'||!!item[filter]));
    $('thread').innerHTML=visible.map(item=>'<div class="message-row '+(item.direction==='out'?'right':'')+'"><label class="message-select" title="Select message"><input type="checkbox" data-select-message="'+item.id+'" '+(selectedMessages.has(item.id)?'checked':'')+' aria-label="Select message"></label><div class="bubble '+(item.direction==='out'?'out':'in')+'">'+renderMessageBody(item)+'<small>'+safe(time(item.time))+(item.handed_off?' · send failed':'')+'</small>'+(item.reaction?'<div class="message-reaction">'+safe(item.reaction)+'</div>':'')+'<div class="bubble-actions"><button type="button" data-copy-message="'+item.id+'">Copy</button><button type="button" data-reply-message="'+item.id+'">Reply</button><button type="button" data-pin-message="'+item.id+'">'+(item.pinned?'Unpin':'Pin')+'</button><button type="button" data-save-message="'+item.id+'">'+(item.saved?'Unsave':'Save')+'</button><button type="button" data-forward-message="'+item.id+'">Forward</button>'+(item.direction==='in'&&item.external_id?'<button type="button" class="reaction-open" data-reaction-open="'+item.id+'" title="Choose emoji reaction">☺️ React</button><div class="reaction-picker" data-reaction-picker="'+item.id+'" hidden></div><button type="button" data-react-message="'+item.id+'" data-emoji="" title="Remove reaction">×</button>':'')+'</div></div></div>').join('')||'<p class="muted">'+(query?'No matching messages.':'No messages in this conversation.')+'</p>';
    document.querySelectorAll('[data-copy-message]').forEach(button=>button.onclick=()=>{const item=messageCache.find(x=>x.id===Number(button.dataset.copyMessage));if(item)navigator.clipboard?.writeText(item.text).catch(()=>showError(new Error('Clipboard unavailable')))});
    document.querySelectorAll('[data-reply-message]').forEach(button=>button.onclick=()=>{const item=messageCache.find(x=>x.id===Number(button.dataset.replyMessage));if(item){replyToMessage=item;$('reply-context').hidden=false;$('reply-context').innerHTML='<strong>Replying to '+safe(item.direction==='out'?'your message':'contact')+':</strong> '+safe(item.text.slice(0,180))+' <button type="button" id="clear-reply">×</button>';$('clear-reply').onclick=clearReply;$('reply-text').focus()}});
    document.querySelectorAll('[data-pin-message]').forEach(button=>button.onclick=()=>toggleMessageFlag(button.dataset.pinMessage,'pinned'));
    document.querySelectorAll('[data-save-message]').forEach(button=>button.onclick=()=>toggleMessageFlag(button.dataset.saveMessage,'saved'));
    document.querySelectorAll('[data-forward-message]').forEach(button=>button.onclick=()=>forwardMessage(button.dataset.forwardMessage));
    document.querySelectorAll('[data-select-message]').forEach(input=>input.onchange=()=>{
      const id=Number(input.dataset.selectMessage);
      if(input.checked&&selectedMessages.size>=100){input.checked=false;showError(new Error('Select up to 100 messages per batch.'));return}
      if(input.checked)selectedMessages.add(id);else selectedMessages.delete(id);
      updateBulkMessageCount();
    });
    updateBulkMessageCount();
    renderReactionPickers();
    renderEmojiAndStickers();
    document.querySelectorAll('[data-react-message]').forEach(button=>{if(!button.onclick)button.onclick=()=>sendMessageReaction(button)});
    $('thread').scrollTop=$('thread').scrollHeight;
  }catch(error){$('thread').textContent=error.message}
}
async function toggleMessageFlag(messageId,flag){
  const item=messageCache.find(message=>message.id===Number(messageId));if(!item)return;
  const next=!item[flag];
  try{
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/messages/'+item.id+'/flags',{method:'PUT',body:JSON.stringify({[flag]:next})});
    item[flag]=next;await loadThread();
  }catch(error){showError(error)}
}
async function forwardMessage(messageId){
  const item=messageCache.find(message=>message.id===Number(messageId));if(!item)return;
  const recipientId=prompt('Destination Instagram user ID (must be an existing permitted DM contact):');
  if(!recipientId||!recipientId.trim())return;
  const note=prompt('Optional note to add above the forwarded text:')||'';
  try{
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/messages/'+item.id+'/forward',{method:'POST',body:JSON.stringify({recipient_id:recipientId.trim(),note})});
    alert('Forwarded text sent.');await loadThreads();
  }catch(error){showError(error)}
}
async function clearReply(){replyToMessage=null;$('reply-context').hidden=true;$('reply-context').textContent=''}
async function loadContact(){
  if(!activeUser)return;
  const contacts=await api('/api/contacts');
  const contact=contacts.find(item=>item.user_id===activeUser)||{};
  $('contact-id').textContent=activeUser;
  $('contact-name').value=contact.display_name||'';
  $('contact-priority').value=contact.priority||'normal';
  $('contact-snooze-status').textContent=contact.snoozed_until?'Snoozed until '+time(contact.snoozed_until):'Not snoozed';
  $('contact-follow-up').value=contact.follow_up_at?new Date(contact.follow_up_at).toISOString().slice(0,16):'';
  $('contact-unsnooze').disabled=!contact.snoozed_until;
  $('contact-tags').value=contact.tags||'';
  $('contact-note').value=contact.note||'';
  $('contact-bot-enabled').checked=contact.bot_enabled!==false;
  $('contact-auto-reactions').checked=contact.auto_reactions_enabled!==false;
  $('contact-blocked').checked=!!contact.blocked;
  $('contact-optout').checked=!!contact.opted_out;
  $('contact-delay-enabled').checked=!!contact.delay_enabled;
  $('contact-delay-min').value=contact.delay_min_seconds??3;
  $('contact-delay-max').value=contact.delay_max_seconds??12;
  $('contact-memory').value=contact.memory_summary||'';
  $('contact-chat-style').value=contact.chat_style||'global';
}
async function loadMedia(){
  if(!activeUser)return;
  const items=await api('/api/conversations/'+encodeURIComponent(activeUser)+'/media');
  $('media-grid').innerHTML=items.length?items.map(item=>{
    const url=mediaUrl(item.url);
    let preview='<p class="muted">Preview unavailable or media link expired.</p>';
    if(url&&(item.type==='image'||item.type==='story_mention'))preview='<img loading="lazy" src="'+safe(url)+'" alt="Instagram media">';
    else if(url&&(item.type==='video'||item.type==='reel'))preview='<video controls preload="metadata" src="'+safe(url)+'"></video>';
    else if(url&&(item.type==='audio'||item.type==='voice'))preview='<audio controls preload="metadata" src="'+safe(url)+'"></audio>';
    return '<article class="media-card"><div class="media-kind">'+safe(item.type.toUpperCase())+'</div>'+preview+'<p>'+safe(item.analysis)+'</p><small>'+safe(time(item.time))+'</small></article>';
  }).join(''):'<p class="muted">No media received in this conversation.</p>';
}
function renderControlStatus(data){
  const status=$('control-status');
  if(!status)return;
  const enabled=!!data.bot_enabled;
  const takeover=!!data.human_takeover;
  status.classList.toggle('is-live',enabled&&!takeover);
  status.classList.toggle('is-paused',!enabled||takeover);
  status.textContent=takeover
    ?'HUMAN TAKEOVER · Automation paused'
    :enabled
      ?'BOT LIVE · Auto-replies and smart reactions enabled'
      :'BOT OFF · Automatic replies and reactions disabled';
}
async function control(key,value){
  const controls=[$('bot'),$('human')];
  controls.forEach(input=>input.disabled=true);
  try{
    await api('/api/control',{method:'POST',body:JSON.stringify({[key]:value})});
    const data=await api('/api/dashboard');
    controls[0].checked=!!data.bot_enabled;
    controls[1].checked=!!data.human_takeover;
    renderControlStatus(data);
  }catch(error){
    showError(error);
    try{
      const data=await api('/api/dashboard');
      controls[0].checked=!!data.bot_enabled;
      controls[1].checked=!!data.human_takeover;
      renderControlStatus(data);
    }catch(refreshError){console.error(refreshError)}
  }finally{
    controls.forEach(input=>input.disabled=false);
  }
}
async function loadQuickReplies(){
  quickReplies=await api('/api/quick-replies');
  $('quick-list').innerHTML=quickReplies.map(item=>'<div class="management-item"><div><strong>'+safe(item.title)+'</strong><p>'+safe(item.body)+'</p></div><button class="danger" data-delete-quick="'+item.id+'">Delete</button></div>').join('')||'<p class="muted">No saved replies yet.</p>';
  $('quick-reply-chips').innerHTML=quickReplies.map(item=>'<button type="button" class="chip" data-insert-quick="'+item.id+'">'+safe(item.title)+'</button>').join('');
  document.querySelectorAll('[data-insert-quick]').forEach(button=>button.onclick=()=>{
    const item=quickReplies.find(reply=>reply.id===Number(button.dataset.insertQuick));
    if(item){$('reply-text').value=item.body;$('reply-text').focus()}
  });
  document.querySelectorAll('[data-delete-quick]').forEach(button=>button.onclick=async()=>{
    try{await api('/api/quick-replies/'+button.dataset.deleteQuick,{method:'DELETE'});await loadQuickReplies()}
    catch(error){showError(error)}
  });
}
async function loadFaqs(){
  const items=await api('/api/faqs');
  $('faq-list').innerHTML=items.map(item=>'<div class="management-item"><div><strong>'+safe(item.keywords)+'</strong><p>'+safe(item.response)+'</p><small>'+(item.enabled?'Active':'Disabled')+'</small></div><button class="danger" data-delete-faq="'+item.id+'">Delete</button></div>').join('')||'<p class="muted">No FAQ automations yet.</p>';
  document.querySelectorAll('[data-delete-faq]').forEach(button=>button.onclick=async()=>{
    try{await api('/api/faqs/'+button.dataset.deleteFaq,{method:'DELETE'});await loadFaqs()}
    catch(error){showError(error)}
  });
}
async function loadActivity(){
  const items=await api('/api/activity');
  $('activity-list').innerHTML=items.map(item=>'<div class="activity-item"><strong>'+safe(item.action)+'</strong><span>'+safe(item.details)+'</span><small>'+safe(time(item.time))+'</small></div>').join('')||'<p class="muted">No admin actions recorded yet.</p>';
}



async function loadFollowUps(){
  const box=$('follow-up-list');
  if(!box)return;
  const scope=$('follow-up-filter')?.value||'due';
  box.innerHTML='<p class="muted">Loading reminders…</p>';
  try{
    const items=await api('/api/follow-ups?scope='+encodeURIComponent(scope)+'&limit=100');
    if(!items.length){
      box.innerHTML='<p class="muted">No reminders in this view. Set a reminder from a conversation’s Contact Controls.</p>';
      return;
    }
    box.innerHTML=items.map(item=>{
      const status=item.overdue?'OVERDUE':'DUE';
      const unread=item.unread_count?' · '+item.unread_count+' unread':'';
      return '<article class="follow-up-item"><div class="follow-up-summary"><strong>'+safe(item.display_name||item.user_id)+'</strong><span class="follow-up-status '+(item.overdue?'overdue':'')+'">'+status+'</span><small>'+safe(time(item.follow_up_at))+safe(unread)+'</small><small>'+safe(item.user_id)+'</small></div><div class="follow-up-item-actions"><button type="button" class="secondary" data-follow-up-open="'+safe(item.user_id)+'">Open chat</button><button type="button" data-follow-up-done="'+safe(item.user_id)+'">Done</button><button type="button" class="secondary" data-follow-up-snooze="'+safe(item.user_id)+'">Snooze 24h</button></div></article>';
    }).join('');
    box.querySelectorAll('[data-follow-up-open]').forEach(button=>button.onclick=()=>openThread(button.dataset.followUpOpen));
    box.querySelectorAll('[data-follow-up-done]').forEach(button=>button.onclick=()=>updateFollowUp(button.dataset.followUpDone,'complete'));
    box.querySelectorAll('[data-follow-up-snooze]').forEach(button=>button.onclick=()=>updateFollowUp(button.dataset.followUpSnooze,'snooze'));
  }catch(error){
    box.innerHTML='<p class="error-text">'+safe(error.message)+'</p>';
  }
}
async function updateFollowUp(userId,action){
  const url='/api/contacts/'+encodeURIComponent(userId)+'/follow-up/'+(action==='complete'?'complete':'snooze');
  try{
    const result=await api(url,{method:'POST'});
    if(action==='complete'&&result.cleared)alert('Follow-up marked complete.');
    if(action==='snooze')alert('Reminder snoozed for 24 hours.');
    await Promise.all([loadFollowUps(),loadThreads()]);
    if(activeUser===userId)await loadContact();
  }catch(error){showError(error)}
}

async function loadPublishing(){
  const items=await api('/api/publishing/posts');
  $('publishing-list').innerHTML=items.length?items.map(item=>{
    const actions=item.status==='scheduled'
      ?'<button class="secondary" data-publish-now="'+item.id+'">Publish now</button><button class="danger" data-cancel-publish="'+item.id+'">Cancel</button>'
      :(item.status==='failed'&&currentRole==='owner'
        ?'<button class="secondary" data-retry-publish="'+item.id+'">Retry after checking Instagram</button>'
        :'');
    const published=item.permalink&&item.status==='published'
      ?'<a href="'+safe(item.permalink)+'" target="_blank" rel="noopener noreferrer">Open Instagram post</a>'
      :'';
    return '<div class="management-item"><div><strong>'+safe(item.media_type)+' · '+safe(item.status.toUpperCase())+'</strong><p>'+safe(item.caption)+'</p><small>'+safe(time(item.scheduled_for))+'</small><p class="error-text">'+safe(item.error)+'</p>'+published+'</div><div class="action-stack">'+actions+'</div></div>';
  }).join(''):'<p class="muted">No scheduled or published posts yet.</p>';
  document.querySelectorAll('[data-publish-now]').forEach(button=>button.onclick=async()=>{
    try{await api('/api/publishing/posts/'+button.dataset.publishNow+'/publish-now',{method:'POST'});await loadPublishing()}
    catch(error){showError(error)}
  });
  document.querySelectorAll('[data-cancel-publish]').forEach(button=>button.onclick=async()=>{
    try{await api('/api/publishing/posts/'+button.dataset.cancelPublish,{method:'DELETE'});await loadPublishing()}
    catch(error){showError(error)}
  });
  document.querySelectorAll('[data-retry-publish]').forEach(button=>button.onclick=async()=>{
    if(!confirm('First check the Instagram account to confirm this post was NOT published. Retrying an expired job may otherwise duplicate the post.'))return;
    button.disabled=true;
    try{
      const result=await api('/api/publishing/posts/'+button.dataset.retryPublish+'/retry',{method:'POST'});
      alert(result.warning||'Publish retry queued.');
      await loadPublishing();
    }catch(error){showError(error);button.disabled=false}
  });
}
function insightValue(item){
  const value=item.values?.length?item.values[item.values.length-1].value:item.value;
  if(value===undefined||value===null)return '—';
  return typeof value==='object'?JSON.stringify(value):String(value);
}
async function loadInsights(){
  $('insights-grid').innerHTML='<p class="muted">Loading Meta insights…</p>';
  try{
    const [insights,posts,stories]=await Promise.all([
      api('/api/instagram/insights'),
      api('/api/instagram/media?limit=12'),
      api('/api/instagram/stories?limit=12')
    ]);
    const metrics=insights.data||[];
    $('insights-grid').innerHTML=metrics.length?metrics.map(item=>'<article class="insight-card"><small>'+safe(item.title||item.name)+'</small><strong>'+safe(insightValue(item))+'</strong><p>'+safe(item.description||item.period||'')+'</p></article>').join(''):'<p class="muted">Meta returned no insight metrics for this account.</p>';
    const rows=posts.data||[];
    $('recent-posts').innerHTML=rows.length?rows.map(item=>{
      const title=(item.caption||item.media_type||'Instagram media').slice(0,160);
      const productType=item.media_product_type||item.media_type||'IMAGE';
      return '<div class="management-item"><div><strong>'+safe(productType)+'</strong><p>'+safe(title)+'</p><small>'+safe(time(item.timestamp))+' · '+safe(item.like_count??'—')+' likes · '+safe(item.comments_count??'—')+' comments</small></div><div class="action-stack"><button class="secondary" data-post-insights="'+safe(item.id)+'" data-product-type="'+safe(productType)+'">Insights</button><button class="secondary" data-comments="'+safe(item.id)+'">View comments</button>'+(item.permalink?'<a href="'+safe(item.permalink)+'" target="_blank" rel="noopener noreferrer">Open post</a>':'')+'</div></div>';
    }).join(''):'<p class="muted">No recent media was returned.</p>';
    document.querySelectorAll('[data-comments]').forEach(button=>button.onclick=()=>loadComments(button.dataset.comments));
    document.querySelectorAll('[data-post-insights]').forEach(button=>button.onclick=()=>loadPostInsights(button.dataset.postInsights,button.dataset.productType));
    const storyRows=stories.data||[];
    $('recent-stories').innerHTML=storyRows.length?storyRows.map(item=>{
      return '<div class="management-item"><div><strong>'+safe(item.media_type||'STORY')+'</strong><p>'+safe(item.caption||'Instagram Story')+'</p><small>'+safe(time(item.timestamp))+'</small></div><div class="action-stack"><button class="secondary" data-story-insights="'+safe(item.id)+'">Insights</button></div></div>';
    }).join(''):'<p class="muted">No active Stories were returned. Meta exposes current Stories within its availability window.</p>';
    document.querySelectorAll('[data-story-insights]').forEach(button=>button.onclick=()=>loadPostInsights(button.dataset.storyInsights,'STORY'));
  }catch(error){
    $('insights-grid').innerHTML='<p class="error-text">'+safe(error.message)+'</p>';
    $('recent-posts').innerHTML='<p class="muted">Account insights, media and Stories require an eligible account, valid Meta token and approved permissions.</p>';
    $('recent-stories').innerHTML='<p class="muted">Story listing unavailable.</p>';
  }
}
async function loadPostInsights(mediaId,productType){
  const kind=String(productType||'IMAGE').toUpperCase();
  let metrics='views,reach,likes,comments,saved,shares,total_interactions';
  if(kind==='REELS'||kind==='VIDEO')metrics='views,reach,likes,comments,saved,shares,total_interactions,ig_reels_avg_watch_time,ig_reels_video_view_total_time,reels_skip_rate';
  if(kind==='STORY')metrics='reach,views,shares,replies,navigation,link_clicks';
  $('post-insights-panel').innerHTML='<h3>Post insights</h3><p class="muted">Loading lifetime metrics…</p>';
  try{
    const result=await api('/api/instagram/media/'+encodeURIComponent(mediaId)+'/insights?metrics='+encodeURIComponent(metrics));
    const items=result.data||[];
    $('post-insights-panel').innerHTML='<h3>Post insights · '+safe(kind)+'</h3>'+(items.length?'<div class="insights-grid">'+items.map(item=>'<article class="insight-card"><small>'+safe(item.title||item.name)+'</small><strong>'+safe(insightValue(item))+'</strong><p>'+safe(item.description||'Lifetime metric')+'</p></article>').join('')+'</div>':'<p class="muted">Meta returned no metrics for this media.</p>');
  }catch(error){$('post-insights-panel').innerHTML='<p class="error-text">'+safe(error.message)+'</p><p class="muted">Some metrics are only available for certain media types or account permissions.</p>'}
}
async function loadPublishingQuota(){
  $('publishing-quota').textContent='Checking quota…';
  try{
    const data=await api('/api/instagram/publishing-quota');
    const hours=Math.round(data.window_seconds/3600);
    $('publishing-quota').textContent='Published '+data.used+' / '+data.limit+' in rolling '+hours+'h · '+data.remaining+' remaining';
  }catch(error){$('publishing-quota').textContent='Quota unavailable: '+error.message}
}
async function loadComments(mediaId){
  $('comments-panel').innerHTML='<h3>Post comments</h3><p class="muted">Loading…</p>';
  try{
    const result=await api('/api/instagram/media/'+encodeURIComponent(mediaId)+'/comments');
    const comments=result.data||[];
    $('comments-panel').innerHTML='<h3>Comments · '+comments.length+'</h3>'+(comments.length?comments.map(item=>'<article class="comment-card"><strong>@'+safe(item.username||item.from?.username||'instagram-user')+'</strong><p>'+safe(item.text||'')+'</p><small>'+safe(time(item.timestamp))+'</small><form class="comment-reply-form" data-comment-form="'+safe(item.id)+'"><input name="message" placeholder="Reply to this comment…" maxlength="1000" required><button>Send reply</button></form></article>').join(''):'<p class="muted">No comments returned for this post.</p>');
    document.querySelectorAll('[data-comment-form]').forEach(form=>form.onsubmit=async event=>{
      event.preventDefault();
      const button=form.querySelector('button');button.disabled=true;
      try{
        await api('/api/instagram/comments/'+encodeURIComponent(form.dataset.commentForm)+'/reply',{method:'POST',body:JSON.stringify({message:form.elements.message.value})});
        form.outerHTML='<p class="muted">Reply sent.</p>';
      }catch(error){showError(error);button.disabled=false}
    });
  }catch(error){$('comments-panel').innerHTML='<p class="error-text">'+safe(error.message)+'</p>'}
}


$('creator-form').onsubmit=async event=>{
  event.preventDefault();
  const button=$('creator-generate');
  button.disabled=true;
  button.textContent='Generating…';
  $('creator-output').innerHTML='<p class="muted">Creating content…</p>';
  try{
    const result=await api('/api/ai/creator-assistant',{method:'POST',body:JSON.stringify({
      task:$('creator-task').value,
      tone:$('creator-tone').value,
      brief:$('creator-brief').value
    })});
    $('creator-output').innerHTML='<pre>'+safe(result.content)+'</pre><button type="button" id="copy-creator-content" class="secondary">Copy content</button>';
    $('copy-creator-content').onclick=()=>navigator.clipboard?.writeText(result.content).then(()=>alert('Creator content copied')).catch(()=>showError(new Error('Clipboard unavailable')));
  }catch(error){
    $('creator-output').innerHTML='<p class="error-text">'+safe(error.message)+'</p>';
  }finally{
    button.disabled=false;
    button.textContent='Generate creator content';
  }
};
$('publish-type').onchange=()=>{
  const carousel=$('publish-type').value==='CAROUSEL';
  $('publish-url').hidden=carousel;
  $('publish-url').required=!carousel;
  $('publish-items').hidden=!carousel;
  $('publish-items').required=carousel;
};
$('publish-form').onsubmit=async event=>{
  event.preventDefault();
  const localTime=$('publish-time').value;
  if(!localTime){showError(new Error('Schedule date and time required'));return}
  const button=$('publish-form').querySelector('button');
  button.disabled=true;
  try{
    const mediaType=$('publish-type').value;
    const mediaItems=mediaType==='CAROUSEL'?$('publish-items').value.split(/\r?\n/).map(line=>line.trim()).filter(Boolean).map(line=>{const split=line.indexOf('|');return split<0?{media_type:'IMAGE',media_url:line}:{media_type:line.slice(0,split).trim().toUpperCase(),media_url:line.slice(split+1).trim()}}):[];
    await api('/api/publishing/posts',{method:'POST',body:JSON.stringify({
      media_type:mediaType,
      media_url:mediaType==='CAROUSEL'?'':$('publish-url').value.trim(),
      media_items:mediaItems,
      caption:$('publish-caption').value,
      scheduled_for:new Date(localTime).toISOString()
    })});
    $('publish-form').reset();$('publish-type').onchange();await loadPublishing();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};
$('load-insights').onclick=loadInsights;
$('check-quota').onclick=loadPublishingQuota;

$('bot').onchange=event=>control('bot_enabled',event.target.checked);
$('human').onchange=event=>control('human_takeover',event.target.checked);
$('refresh').onclick=load;
$('thread-search').oninput=()=>loadThreads().catch(showError);
function readSavedInboxViews(){
  try{const value=JSON.parse(localStorage.getItem(SAVED_INBOX_VIEWS_KEY)||'[]');return Array.isArray(value)?value.filter(item=>item&&typeof item.name==='string'&&typeof item.query==='string'&&typeof item.filter==='string').slice(0,30):[]}catch{return []}
}
function renderSavedInboxViews(){
  const select=$('saved-inbox-views');if(!select)return;
  const views=readSavedInboxViews();
  select.innerHTML='<option value="">Saved views…</option>'+views.map((view,index)=>'<option value="'+index+'">'+safe(view.name)+'</option>').join('');
}
$('save-inbox-view').onclick=()=>{
  const name=prompt('Name this inbox view (e.g. VIP urgent, unread leads):');
  if(!name||!name.trim())return;
  const views=readSavedInboxViews();
  const clean=name.trim().slice(0,50);
  const existing=views.findIndex(view=>view.name.toLocaleLowerCase()===clean.toLocaleLowerCase());
  const view={name:clean,query:$('thread-search').value||'',filter:$('bulk-contact-filter').value||'all'};
  if(existing>=0)views[existing]=view;else views.unshift(view);
  localStorage.setItem(SAVED_INBOX_VIEWS_KEY,JSON.stringify(views.slice(0,30)));
  renderSavedInboxViews();$('saved-inbox-views').value=String(Math.max(0,views.findIndex(item=>item.name===clean)));
};
$('saved-inbox-views').onchange=()=>{
  const index=Number($('saved-inbox-views').value);
  if($('saved-inbox-views').value==='')return;
  const view=readSavedInboxViews()[index];if(!view)return;
  $('thread-search').value=view.query;$('bulk-contact-filter').value=view.filter;
  selectedContacts.clear();loadThreads().catch(showError);
};
$('delete-inbox-view').onclick=()=>{
  const index=Number($('saved-inbox-views').value);if($('saved-inbox-views').value===''||!Number.isInteger(index))return;
  const views=readSavedInboxViews();const removed=views[index];if(!removed)return;
  if(!confirm('Delete saved view "'+removed.name+'"?'))return;
  views.splice(index,1);localStorage.setItem(SAVED_INBOX_VIEWS_KEY,JSON.stringify(views));renderSavedInboxViews();
};
renderSavedInboxViews();
function updateBulkContactCount(){
  $('bulk-selected-count').textContent=selectedContacts.size+' selected';
  const visible=[...document.querySelectorAll('[data-select-contact]')];
  $('bulk-select-visible').checked=visible.length>0&&visible.every(input=>input.checked);
  $('bulk-select-visible').indeterminate=visible.some(input=>input.checked)&&!$('bulk-select-visible').checked;
}
$('bulk-select-visible').onchange=event=>{
  document.querySelectorAll('[data-select-contact]').forEach(input=>{
    const shouldSelect=event.target.checked&&selectedContacts.size<100;
    input.checked=shouldSelect;
    if(shouldSelect)selectedContacts.add(input.dataset.selectContact);else selectedContacts.delete(input.dataset.selectContact);
  });
  updateBulkContactCount();
};
$('bulk-contact-filter').onchange=()=>loadThreads().catch(showError);
$('bulk-contact-clear').onclick=()=>{selectedContacts.clear();loadThreads().catch(showError)};
$('bulk-contact-apply').onclick=async()=>{
  const ids=[...selectedContacts];
  if(!ids.length){showError(new Error('Select at least one conversation first.'));return}
  const action=$('bulk-contact-action').value;
  const tag=$('bulk-contact-tag').value.trim();
  if((action==='add_tag'||action==='remove_tag')&&!tag){showError(new Error('Enter a tag for this action.'));return}
  const label=$('bulk-contact-action').selectedOptions[0]?.textContent||action;
  if(!confirm(label+' for '+ids.length+' selected contact(s)?'))return;
  const button=$('bulk-contact-apply');button.disabled=true;
  try{
    const result=await api('/api/contacts/bulk',{method:'POST',body:JSON.stringify({user_ids:ids,action,...((action==='add_tag'||action==='remove_tag')?{tag}:{})})});
    selectedContacts.clear();
    alert(result.updated+' contact(s) updated.');
    await loadThreads();
    if(activeUser)await loadContact();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};
$('follow-up-filter').onchange=()=>loadFollowUps().catch(showError);
$('follow-up-refresh').onclick=()=>loadFollowUps().catch(showError);
$('message-search').oninput=()=>{if(activeUser)loadThread()};
$('message-filter').onchange=()=>{if(activeUser)loadThread()};
$('thread-refresh').onclick=()=>loadThread();
function updateBulkMessageCount(){
  $('bulk-message-count').textContent=selectedMessages.size+' selected';
  $('bulk-message-select-visible').disabled=!activeUser;
  $('bulk-message-apply').disabled=!activeUser||selectedMessages.size===0;
  $('bulk-message-clear').disabled=selectedMessages.size===0;
  const visible=[...document.querySelectorAll('[data-select-message]')];
  $('bulk-message-select-visible').checked=visible.length>0&&visible.every(input=>input.checked);
  $('bulk-message-select-visible').indeterminate=visible.some(input=>input.checked)&&!$('bulk-message-select-visible').checked;
}
$('bulk-message-select-visible').onchange=event=>{
  document.querySelectorAll('[data-select-message]').forEach(input=>{
    const shouldSelect=event.target.checked&&selectedMessages.size<100;
    input.checked=shouldSelect;
    if(shouldSelect)selectedMessages.add(Number(input.dataset.selectMessage));else selectedMessages.delete(Number(input.dataset.selectMessage));
  });
  updateBulkMessageCount();
};
$('bulk-message-clear').onclick=()=>{selectedMessages.clear();loadThread().catch(showError)};
$('bulk-message-apply').onclick=async()=>{
  const ids=[...selectedMessages];if(!ids.length)return;
  const action=$('bulk-message-action').value;
  const payload=action==='pin'?{pinned:true}:action==='unpin'?{pinned:false}:action==='save'?{saved:true}:{saved:false};
  if(!confirm('Apply '+action+' to '+ids.length+' selected message(s)?'))return;
  const button=$('bulk-message-apply');button.disabled=true;
  try{
    const result=await api('/api/messages/bulk/flags',{method:'POST',body:JSON.stringify({message_ids:ids,...payload})});
    selectedMessages.clear();alert(result.updated+' message(s) updated.');await loadThread();
  }catch(error){showError(error)}
  finally{updateBulkMessageCount()}
};
$('reply-text').oninput=updateComposerCount;
function updateComposerCount(){$('composer-count').textContent=$('reply-text').value.length+' / 1500'}
$('test').onsubmit=async event=>{
  event.preventDefault();
  const text=$('prompt').value.trim();if(!text)return;
  $('prompt').value='';
  $('chat').insertAdjacentHTML('beforeend','<div class="message-row right"><div class="bubble out">'+safe(text)+'</div></div>');
  try{
    const result=await api('/api/test-chat',{method:'POST',body:JSON.stringify({message:text})});
    $('chat').insertAdjacentHTML('beforeend','<div class="message-row"><div class="bubble bot">'+safe(result.reply)+'</div></div>');
    $('chat').scrollTop=$('chat').scrollHeight;
    await load();
  }catch(error){$('chat').insertAdjacentHTML('beforeend','<p class="muted">'+safe(error.message)+'</p>')}
};

async function stopVoiceRecording(){
  if(voiceRecorder&&voiceRecorder.state!=='inactive')voiceRecorder.stop();
}
$('voice-record').onclick=async()=>{
  if(!activeUser)return;
  if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){showError(new Error('Voice recording is not supported in this browser.'));return}
  try{
    voiceStream=await navigator.mediaDevices.getUserMedia({audio:true});
    const preferred=['audio/mp4','audio/webm;codecs=opus','audio/webm'];
    const mimeType=preferred.find(type=>MediaRecorder.isTypeSupported(type));
    voiceRecorder=mimeType?new MediaRecorder(voiceStream,{mimeType}):new MediaRecorder(voiceStream);
    voiceChunks=[];voiceBlob=null;
    voiceRecorder.ondataavailable=event=>{if(event.data?.size)voiceChunks.push(event.data)};
    voiceRecorder.onstop=()=>{
      clearTimeout(voiceTimer);voiceTimer=null;
      voiceStream?.getTracks().forEach(track=>track.stop());voiceStream=null;
      voiceBlob=new Blob(voiceChunks,{type:voiceRecorder.mimeType||'audio/webm'});
      $('voice-preview').src=URL.createObjectURL(voiceBlob);
      $('voice-preview').hidden=false;$('voice-send').hidden=false;$('voice-send').disabled=false;
      $('voice-record').disabled=false;$('voice-stop').disabled=true;
      $('voice-status').textContent='Preview ready · '+(voiceBlob.size/1024).toFixed(0)+' KB';
    };
    voiceRecorder.start(1000);
    $('voice-record').disabled=true;$('voice-stop').disabled=false;$('voice-send').disabled=true;
    $('voice-preview').hidden=true;$('voice-send').hidden=true;
    $('voice-status').textContent='Recording… maximum 2 minutes';
    voiceTimer=setTimeout(()=>stopVoiceRecording(),120000);
  }catch(error){voiceStream?.getTracks().forEach(track=>track.stop());voiceStream=null;showError(error)}
};
$('voice-stop').onclick=()=>stopVoiceRecording();
$('voice-send').onclick=async()=>{
  if(!activeUser||!voiceBlob)return;
  const button=$('voice-send');button.disabled=true;
  try{
    const form=new FormData();
    const mime=voiceBlob.type.toLowerCase();
    const ext=mime.includes('mp4')?'m4a':mime.includes('ogg')?'ogg':mime.includes('mpeg')?'mp3':mime.includes('wav')?'wav':'webm';
    form.append('upload',voiceBlob,'voice-note.'+ext);
    const response=await fetch('/api/conversations/'+encodeURIComponent(activeUser)+'/voice',{method:'POST',body:form});
    if(!response.ok){let detail='HTTP '+response.status;try{const body=await response.json();detail=body.detail||detail}catch{}throw Error(detail)}
    $('voice-preview').pause();$('voice-preview').removeAttribute('src');$('voice-preview').hidden=true;
    $('voice-send').hidden=true;voiceBlob=null;voiceChunks=[];
    $('voice-status').textContent='Voice note sent';
    await loadThread();await loadThreads();await loadMedia();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};

$('attachment-form').onsubmit=async event=>{
  event.preventDefault();
  if(!activeUser)return;
  const url=$('attachment-url').value.trim();
  if(!url)return;
  const button=$('attachment-send');button.disabled=true;
  try{
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/attachment',{method:'POST',body:JSON.stringify({media_type:$('attachment-type').value,media_url:url})});
    $('attachment-url').value='';
    await loadThread();await loadThreads();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};

$('reply').onsubmit=async event=>{
  event.preventDefault();
  const text=$('reply-text').value.trim();if(!activeUser||!text)return;
  $('reply-send').disabled=true;
  try{
    const outgoing=replyToMessage?'↪ Reply to: '+replyToMessage.text.slice(0,180)+'\n\n'+text:text;
    await stopRemoteTyping();
    $('typing-preview').hidden=true;
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/reply',{method:'POST',body:JSON.stringify({message:outgoing})});
    $('reply-text').value='';clearReply();updateComposerCount();
    await loadThread();await loadThreads();
  }catch(error){showError(error)}
  finally{$('reply-send').disabled=false}
};
$('contact-snooze-day').onclick=async()=>{
  if(!activeUser)return;
  const until=new Date(Date.now()+24*60*60*1000).toISOString();
  try{await api('/api/contacts/'+encodeURIComponent(activeUser),{method:'PUT',body:JSON.stringify({snoozed_until:until})});await loadContact();await loadThreads()}
  catch(error){showError(error)}
};
$('contact-unsnooze').onclick=async()=>{
  if(!activeUser)return;
  try{await api('/api/contacts/'+encodeURIComponent(activeUser),{method:'PUT',body:JSON.stringify({snoozed_until:null})});await loadContact();await loadThreads()}
  catch(error){showError(error)}
};
$('save-contact').onclick=async()=>{
  if(!activeUser)return;
  const payload={
    display_name:$('contact-name').value,
    priority:$('contact-priority').value,
    follow_up_at:$('contact-follow-up').value?new Date($('contact-follow-up').value).toISOString():null,
    tags:$('contact-tags').value,
    note:$('contact-note').value,
    bot_enabled:$('contact-bot-enabled').checked,
    auto_reactions_enabled:$('contact-auto-reactions').checked,
    blocked:$('contact-blocked').checked,
    opted_out:$('contact-optout').checked,
    delay_enabled:$('contact-delay-enabled').checked,
    delay_min_seconds:Number($('contact-delay-min').value||0),
    delay_max_seconds:Number($('contact-delay-max').value||0),
    memory_summary:$('contact-memory').value,
    chat_style:$('contact-chat-style').value
  };
  try{await api('/api/contacts/'+encodeURIComponent(activeUser),{method:'PUT',body:JSON.stringify(payload)});await loadThreads();alert('Contact settings saved')}
  catch(error){showError(error)}
};
$('delete-contact-data').onclick=async()=>{
  if(!activeUser)return;
  const user=activeUser;
  if(!confirm('Permanently delete '+user+' and all locally stored conversation messages and media-analysis records? This does not delete Instagram/Meta copies or exported backups.'))return;
  const button=$('delete-contact-data');button.disabled=true;button.textContent='Deleting…';
  try{
    const result=await api('/api/privacy/contacts/'+encodeURIComponent(user),{method:'DELETE'});
    activeUser=null;
    $('thread-title').textContent='Choose a conversation';
    $('thread').innerHTML='<p class="muted">Local contact data deleted.</p>';
    ['reply-text','reply-send','attachment-url','attachment-send','voice-record','emoji-toggle','sticker-toggle','sticker-url','sticker-url-send','contact-name','contact-tags','contact-note','contact-priority','contact-follow-up','contact-snooze-day','contact-unsnooze','contact-bot-enabled','contact-auto-reactions','contact-blocked','contact-optout','contact-delay-enabled','contact-delay-min','contact-delay-max','contact-memory','contact-chat-style','save-contact','delete-contact-data'].forEach(id=>$(id).disabled=true);
    alert('Deleted '+result.messages_deleted+' messages and '+result.media_records_deleted+' media-analysis records.');
    await loadThreads();
  }catch(error){showError(error)}
  finally{button.textContent='Delete local contact data';button.disabled=!activeUser}
};

$('quick-form').onsubmit=async event=>{
  event.preventDefault();
  try{
    await api('/api/quick-replies',{method:'POST',body:JSON.stringify({title:$('quick-title').value,body:$('quick-body').value})});
    $('quick-form').reset();await loadQuickReplies();
  }catch(error){showError(error)}
};
$('faq-form').onsubmit=async event=>{
  event.preventDefault();
  try{
    await api('/api/faqs',{method:'POST',body:JSON.stringify({keywords:$('faq-keywords').value,response:$('faq-response').value,enabled:true})});
    $('faq-form').reset();await loadFaqs();
  }catch(error){showError(error)}
};


function renderMessageBody(item){
  const prefix=item.text.startsWith('[STICKER] ')?'[STICKER] ':item.text.startsWith('[image attachment] ')?'[image attachment] ':'';
  if(!prefix)return safe(item.text);
  const url=item.text.slice(prefix.length).trim();
  try{
    const parsed=new URL(url);
    if(parsed.protocol!=='https:')return safe(item.text);
    return '<img class="chat-sticker" src="'+safe(parsed.href)+'" alt="Sticker attachment" loading="lazy">';
  }catch{return safe(item.text)}
}
const EMOJI_GROUPS={
  "😀 Faces":["😀","😂","🤣","🥹","🥰","😍","😘","😉","😏","🥺","😭","😎","🤭","🫣","😈","🤡","💀","🤔","😴","😮‍💨"],
  "❤️ Love":["❤️","🩷","🧡","💛","💚","💙","💜","🖤","🤍","💕","💞","💓","💗","💖","💘","💝","❤️‍🔥","💋","🫦"],
  "🙌 Gestures":["👍","👎","👏","🙌","🫶","🤝","🙏","💪","🤌","✌️","🤞","👀","💅"],
  "✨ Aesthetic":["✨","🔥","💯","⭐","🌙","🌹","🌷","🪷","🎀","🎉","🦋","🫧","🧸","🪩","💍","🥂","🍓","🍒","🫀","🧿"]
};
const STICKER_PACKS={
  "Cute":["🥹💗","🧸💕","🐻‍❄️✨","🌷🫶","🎀🥰","🦋💞","🐱💋","🍓💌"],
  "Love":["💋❤️","🫦❤️‍🔥","😘💞","💍🥹","🫶💗","🌹💌","💕♾️","🥰🫀"],
  "Mood":["😏🔥","😭🫠","🤡🚩","💀😂","😈🖤","🥵🌶️","👀🍿","😮‍💨✨"],
  "Aesthetic":["🌙🕯️","🪷✨","🦢🤍","🪐💫","🖤🥀","🌸🎀","🫧💎","☁️🩵"]
};
function renderEmojiAndStickers(){
  const emoji=$('emoji-panel'),stickers=$('sticker-panel');
  if(!emoji.dataset.ready){
    emoji.innerHTML=Object.entries(EMOJI_GROUPS).map(([name,items])=>'<section><small>'+safe(name)+'</small><div class="emoji-grid">'+items.map(value=>'<button type="button" data-insert-emoji="'+value+'">'+value+'</button>').join('')+'</div></section>').join('');
    emoji.querySelectorAll('[data-insert-emoji]').forEach(button=>button.onclick=()=>insertAtCursor($('reply-text'),button.dataset.insertEmoji));
    emoji.dataset.ready='1';
  }
  if(!stickers.dataset.ready){
    stickers.innerHTML=Object.entries(STICKER_PACKS).map(([name,items])=>'<section><small>'+safe(name)+' sticker pack</small><div class="sticker-grid">'+items.map(value=>'<button type="button" class="text-sticker" data-send-sticker="'+value+'"><span>'+value+'</span></button>').join('')+'</div></section>').join('');
    stickers.querySelectorAll('[data-send-sticker]').forEach(button=>button.onclick=()=>sendTextSticker(button.dataset.sendSticker));
    stickers.dataset.ready='1';
  }
}
function insertAtCursor(input,value){
  if(input.disabled)return;
  const start=input.selectionStart??input.value.length,end=input.selectionEnd??input.value.length;
  input.value=input.value.slice(0,start)+value+input.value.slice(end);
  input.focus();input.setSelectionRange(start+value.length,start+value.length);updateComposerCount();showLocalTyping();scheduleRemoteTyping();
}
function sendTextSticker(value){
  if(!activeUser)return;
  $('sticker-panel').hidden=true;
  $('reply-text').value=value;
  $('reply').requestSubmit();
}
function showLocalTyping(){
  $('typing-preview').hidden=false;
  clearTimeout(typingIdleTimer);
  typingIdleTimer=setTimeout(()=>{$('typing-preview').hidden=true;stopRemoteTyping()},1800);
}
function scheduleRemoteTyping(){
  if(!activeUser||typingRemoteTimer)return;
  typingRemoteTimer=setTimeout(async()=>{
    typingRemoteTimer=null;
    try{
      const result=await api('/api/conversations/'+encodeURIComponent(activeUser)+'/typing',{method:'POST',body:JSON.stringify({action:'typing_on'})});
      typingRemoteActive=!!result.supported;
    }catch{}
  },500);
}
async function stopRemoteTyping(){
  clearTimeout(typingRemoteTimer);typingRemoteTimer=null;
  if(!activeUser||!typingRemoteActive)return;
  typingRemoteActive=false;
  try{await api('/api/conversations/'+encodeURIComponent(activeUser)+'/typing',{method:'POST',body:JSON.stringify({action:'typing_off'})})}catch{}
}
$('emoji-toggle').onclick=()=>{$('emoji-panel').hidden=!$('emoji-panel').hidden;$('sticker-panel').hidden=true;renderEmojiAndStickers()};
$('sticker-toggle').onclick=()=>{$('sticker-panel').hidden=!$('sticker-panel').hidden;$('emoji-panel').hidden=true;renderEmojiAndStickers()};
$('sticker-url-send').onclick=async()=>{
  if(!activeUser)return;
  const url=$('sticker-url').value.trim();if(!url)return;
  const button=$('sticker-url-send');button.disabled=true;
  try{
    await api('/api/conversations/'+encodeURIComponent(activeUser)+'/attachment',{method:'POST',body:JSON.stringify({media_type:'image',media_url:url})});
    $('sticker-url').value='';await loadThread();await loadThreads();
  }catch(error){showError(error)}
  finally{button.disabled=false}
};
$('reply-text').addEventListener('input',()=>{showLocalTyping();scheduleRemoteTyping()});

const billingReturn=new URLSearchParams(window.location.search).get('billing');
if(billingReturn==='return')$('billing-result').textContent='Checkout flow returned. Refresh status after Safepay webhook confirmation; the redirect alone does not activate a subscription.';
if(billingReturn==='cancel')$('billing-result').textContent='Checkout was cancelled or closed. No subscription was activated by this redirect.';
load();
setInterval(()=>{loadThreads().catch(console.error);if(activeUser)loadThread().catch(console.error)},5000);
setInterval(()=>loadSafepayBilling().catch(console.error),60000);
setInterval(()=>loadFollowUps().catch(console.error),30000);
setInterval(()=>{if(currentRole==='owner'&&$('webhook-queue-panel')&&!$('webhook-queue-panel').hidden)loadWebhookQueue().catch(console.error)},30000);
