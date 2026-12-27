let showCopied = false;
const $ = s => document.querySelector(s);
let selected = '', filter = 'all', offset = 0, total = 0, rooms = [], busy = false;
const limit = 20;
const states = {recording:'正在录制',checking:'检查开播',waiting:'等待开播',idle:'等待开播',retrying:'重连中',stopped:'已暂停',needs_attention:'需要处理',finished:'已结束',interrupted:'录制中断',waiting_audio:'等待新音频',complete:'已转写',pending:'排队转写',processing:'转写中',needs_setup:'模型未就绪',not_requested:'尚未转写'};
const e = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date = value => value ? new Date(value).toLocaleString('zh-CN', {timeZone:'Asia/Shanghai',hour12:false}) : '—';
const duration = n => `${Math.floor((n||0)/60)} 分 ${Math.round((n||0)%60)} 秒`;
async function api(path, method='GET', body){
  const r = await fetch(`./api/${path}`, {method,headers:body?{'Content-Type':'application/json'}:{},body:body?JSON.stringify(body):undefined});
  if(!r.ok){let message;try{message=(await r.json()).detail;}catch{message=`请求失败 (${r.status})`;}throw Error(typeof message==='string'?message:JSON.stringify(message));}
  return r.json();
}
function notice(text){$('#notice').textContent=text;$('#notice').style.display='block';clearTimeout(notice.timer);notice.timer=setTimeout(()=>$('#notice').style.display='none',6000);}
function roomName(room){return room.name || room.monitor.anchor_name || room.room_id;}
async function copyTranscript(text){
 if(navigator.clipboard?.writeText){try{await navigator.clipboard.writeText(text);return;}catch{}}
 const input=document.createElement('textarea');input.value=text;input.readOnly=true;input.style.cssText='position:fixed;left:-9999px;top:0';document.body.append(input);
 try{input.select();input.setSelectionRange(0,input.value.length);if(!document.execCommand('copy'))throw Error('无法自动复制，请打开“查看文字”后手动复制。');}finally{input.remove();}
}
async function copyAndRecord(sessionId,text){
 await copyTranscript(text);
 const eventId=(typeof crypto.randomUUID==='function'?crypto.randomUUID():'10000000-1000-4000-8000-100000000000'.replace(/[018]/g,c=>(Number(c)^crypto.getRandomValues(new Uint8Array(1))[0]&15>>Number(c)/4).toString(16)));
 let recorded=false;
 for(let attempt=0;attempt<2;attempt++){
  try{await api(`sessions/${sessionId}/transcript/copy`,'POST',{event_id:eventId});recorded=true;break;}catch{}
 }
 notice(recorded?'文字稿已复制，复制次数已更新。':'文字稿已复制，次数同步未确认，请稍后刷新。');
 if(recorded)await refresh();
}
async function refresh(){
 if(busy)return;busy=true;
 try{
  const [subscriptions,library,status]=await Promise.all([api('subscriptions'),api(`library?limit=${limit}&offset=${offset}&hide_copied=${!showCopied}${selected?'&room_id='+encodeURIComponent(selected):''}&state=${filter}`),api('analysis/status')]);
  rooms=subscriptions;total=library.total;
 if(offset>0 && offset>=total){offset=Math.max(0,Math.floor((total-1)/limit)*limit);busy=false;return refresh();}
  $('#count').textContent=rooms.length;$('#live-count').textContent=rooms.filter(r=>r.monitor.state==='recording').length;$('#session-count').textContent=total;
  $('#health').textContent=status.models.ready?'服务运行正常':'语音模型未就绪';
  $('#queue').textContent=status.last_error?`转写提示：${status.last_error}`:status.worker_state==='processing'?'正在转写，文字稿会持续更新；录制中的场次可下载已识别部分。':'每 5 秒自动更新。';
  $('#library-title').textContent=selected?`${roomName(rooms.find(r=>r.room_id===selected)||{room_id:selected,monitor:{}})} · 场次`:'全部录制场次';
  $('#rooms').innerHTML=rooms.map(r=>`<div class="room ${selected===r.room_id?'active':''}"><div class="room-title">${e(roomName(r))}</div><div class="muted">房间 ${e(r.room_id)}</div><p><span class="badge ${r.monitor.state==='recording'?'live':''}">${e(states[r.monitor.state]||r.monitor.state)}</span> <span class="muted">${r.realtime_analysis?'自动转写':'仅录音'}</span></p>${r.monitor.last_error?`<div class="muted error">${e(r.monitor.last_error)}</div>`:''}<div class="actions"><button data-action="view" data-room="${e(r.room_id)}">查看场次</button><button data-action="toggle" data-room="${e(r.room_id)}">${r.enabled?'暂停':'启用'}</button><button data-action="rename" data-room="${e(r.room_id)}">改名</button><button data-action="asr" data-room="${e(r.room_id)}">${r.realtime_analysis?'关闭转写':'开启转写'}</button><button class="danger" data-action="remove" data-room="${e(r.room_id)}">移除</button></div></div>`).join('')||'<p class="muted">添加第一个直播间，开播后自动录音。</p>';
  $('#sessions').innerHTML=library.items.map(s=>`<article class="session"><div><h3>${e(s.title||'未命名直播')} <span class="badge ${s.recording?'live':''}">${e(states[s.recording_state]||s.recording_state)}</span></h3><div>${e(s.anchor_name||s.room_id)}</div><div class="meta">${e(date(s.started_at))} ${s.ended_at?'— '+e(date(s.ended_at)):''}</div><div class="muted">累计录制 ${duration(s.duration_seconds)} · ${s.segment_count} 个音频片段 · ${e(states[s.analysis.state]||s.analysis.state)}${s.analysis.backlog_seconds>0?' · 待转写 '+duration(s.analysis.backlog_seconds):''}</div>${s.analysis.last_error?`<div class="muted error">${e(s.analysis.last_error)}</div>`:''}</div><div class="actions">${s.transcript_available?`<button data-session="${s.id}" data-action="archive" ${s.flomo?'disabled':''}>${s.flomo?(s.flomo.state==='saved'?'已存 flomo':'flomo 处理中'):'存入 flomo'}</button>`:''}<button data-session="${s.id}" data-action="audio" ${s.audio_remaining ? "" : "disabled"}>${s.audio_remaining ? "待清理录音" : "录音已清理"}</button><button data-session="${s.id}" data-action="preview" ${s.transcript_available?'':'disabled'}>查看文字</button><button data-session="${s.id}" data-action="copy" ${s.transcript_available?'':'disabled'}>复制文字稿</button>${s.transcript_available?`<span class="muted" style="flex-basis:100%;text-align:right;color:${s.download_count?'#23674f':'#77867c'}">${s.download_count?'已下载 '+s.download_count+' 次':'尚未下载文字稿'} · ${s.copy_count?'已复制 '+s.copy_count+' 次':'尚未复制文字稿'}</span><button data-session="${s.id}" data-action="download" data-format="txt">下载文字稿${s.ended_at?'':'（已识别部分）'}</button><button data-session="${s.id}" data-action="download" data-format="md">Markdown</button>`:`<button data-session="${s.id}" data-action="transcribe">生成文字稿</button>`}</div></article>`).join('')||'<div class="empty">当前筛选下没有场次。可点击“显示全部”查看已复制的记录。</div>';
  $('#page').textContent=`${Math.floor(offset/limit)+1} / ${Math.max(1,Math.ceil(total/limit))}`;$('#prev').disabled=offset===0;$('#next').disabled=offset+limit>=total;
 }catch(error){$('#health').textContent='连接异常';notice(error.message);}finally{busy=false;}
}
$('#add').onsubmit=async event=>{event.preventDefault();const button=event.target.querySelector('button');button.disabled=true;try{await api('subscriptions','POST',{room:$('#room').value.trim(),name:$('#name').value.trim(),enabled:true,realtime_analysis:true});event.target.reset();notice('已添加订阅，正在等待开播。');await refresh();}catch(error){notice(error.message);}finally{button.disabled=false;}};
$('#rooms').onclick=async event=>{
 const button=event.target.closest('button');if(!button)return;const room=rooms.find(r=>r.room_id===button.dataset.room);if(!room)return;
 try{switch(button.dataset.action){
 case 'view':selected=room.room_id;offset=0;break;
 case 'toggle':await api(`subscriptions/${room.room_id}`,'PATCH',{enabled:!room.enabled});break;
 case 'asr':await api(`subscriptions/${room.room_id}`,'PATCH',{realtime_analysis:!room.realtime_analysis});break;
 case 'rename':{const name=prompt('订阅备注',room.name);if(name!==null)await api(`subscriptions/${room.room_id}`,'PATCH',{name});break;}
 case 'remove':if(!confirm('移除此订阅并停止监听？历史录音和文字稿会保留。'))return;await api(`subscriptions/${room.room_id}`,'DELETE');if(selected===room.room_id)selected='';break;
 }await refresh();}catch(error){notice(error.message);}
};
$('#all').onclick=()=>{selected='';offset=0;refresh();};
document.querySelectorAll('[data-filter]').forEach(button=>button.onclick=()=>{filter=button.dataset.filter;offset=0;document.querySelectorAll('[data-filter]').forEach(b=>b.classList.toggle('selected',b===button));refresh();});
$('#prev').onclick=()=>{offset=Math.max(0,offset-limit);refresh();};$('#next').onclick=()=>{offset+=limit;refresh();};$('#close').onclick=()=>$('#detail').close();
$('#sessions').onclick=async event=>{
 const button=event.target.closest('button');if(!button)return;const id=button.dataset.session;if(!id)return;button.disabled=true;
 try{
  if(button.dataset.action==='archive'){await api(`capture/sessions/${id}`,'POST',{});notice('已加入 flomo 原文整理队列，可在“视频整理与 flomo”查看进度。');await refresh();return;}
  if(button.dataset.action==='copy'){const r=await fetch(`./api/sessions/${id}/transcript`);if(!r.ok)throw Error('文字稿暂时无法读取');await copyAndRecord(id,await r.text());return;}
  if(button.dataset.action==='download'){
   const format=button.dataset.format;
   const r=await fetch(`./api/sessions/${id}/transcript/download`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({format})});
   if(!r.ok){let message='下载失败';try{message=(await r.json()).detail;}catch{}throw Error(message);}
   const blob=await r.blob(),url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${id}.${format}`;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),60000);
   notice('文字稿已下载，下载次数已更新。');await refresh();return;
  }
  if(button.dataset.action==='transcribe'){await api(`sessions/${id}/analysis`,'POST',{retry:true});notice('已加入转写队列。');await refresh();return;}
  $('#copy-preview').style.display=button.dataset.action==='preview'?'inline-block':'none';
  $('#detail').dataset.sessionId=id;$('#detail-body').replaceChildren();$('#detail-title').textContent=button.dataset.action==='audio'?'本场录音':'本场文字稿';
  if(button.dataset.action==='preview'){
   const r=await fetch(`./api/sessions/${id}/transcript?format=txt`);if(!r.ok)throw Error('文字稿暂时无法读取');const pre=document.createElement('pre');pre.textContent=await r.text();$('#detail-body').append(pre);
  }else{
   const segments=await api(`sessions/${id}/segments`);
   $('#detail-body').innerHTML=segments.filter(s=>s.state==='ready' && !s.audio_deleted).map(s=>`<div class="room"><div>${e(date(s.start_at))} · 片段 ${s.sequence}</div><audio controls preload="none" src="./api/segments/${s.id}/audio"></audio><a class="button" download href="./api/segments/${s.id}/audio?download=true">下载本段录音</a></div>`).join('')||'<p>已转写录音已自动清理，文字稿仍可查看和下载。</p>';
  }$('#detail').showModal();
 }catch(error){notice(error.message);}finally{button.disabled=false;}
};
refresh();setInterval(refresh,5000);

$('#copy-preview').onclick=async()=>{try{const pre=$('#detail-body pre');if(!pre)throw Error('暂无可复制的文字稿。');await copyAndRecord($('#detail').dataset.sessionId,pre.textContent);}catch(error){notice(error.message);}};

$('#show-all').onclick=()=>{showCopied=!showCopied;offset=0;$('#show-all').textContent=showCopied?'只看未复制':'显示全部';$('#show-all').setAttribute('aria-pressed',String(showCopied));$('#copy-filter-note').textContent=showCopied?'当前显示全部记录（含已复制）':'当前仅显示未复制的记录';refresh();};
