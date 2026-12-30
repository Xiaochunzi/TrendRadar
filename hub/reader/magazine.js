/* Daily original explanations of privately authorized IMA magazine articles. */
(()=>{
const $m=s=>document.querySelector(s),escm=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let active=false,statusM=null,mode='latest',state='all',entries=[],sequence=0,job=null,currentArticle=null;
const pane=document.createElement('section');pane.id='magazinePane';pane.className='media-shell';pane.hidden=true;
pane.innerHTML='<div class="media-heading"><div><div class="eyebrow">SANLIAN · A STORY A DAY</div><h1>三联生活周刊</h1><p>从你的期刊收藏里，每天读懂一篇文章。</p></div><div class="media-stats" id="magazineCount"></div></div>'+
 '<div id="magazineStatus" class="media-status"></div><div class="magazine-toolbar"><div class="tabs"><button data-m-mode="latest" class="active">每日选读</button><button data-m-mode="archive">往期讲解</button></div><button id="magazineRefresh" class="more">刷新 ↻</button></div>'+
 '<div id="magazineNotice" class="magazine-notice" hidden></div><div id="magazineFilters" hidden><select id="magazineReadFilter" aria-label="期刊阅读状态"><option value="all">全部讲解</option><option value="unread">我还没读</option><option value="read">我已读过</option></select></div>'+
 '<div id="magazineBody" aria-live="polite"></div><button id="magazineMore" class="more" hidden>更多往期 ↓</button><p class="media-note">选自 IMA「认知提升」中的期刊收藏。先逐段保守精校，再生成 AI 总结与讲解；开启每日 Kindle 合刊时，与营养、博主及直播内容合并发送。原作者观点、历史背景和事实判断请以原刊为准。</p>';
$m('#creatorViews').after(pane);
const call=(path,data)=>api('magazine/'+path,data);
async function run(fn){try{await fn()}catch(e){toast(e.message)}}
async function refresh(){
 statusM=await call('status');job=statusM.running?.id||job;
 $m('#magazineCount').textContent=statusM.unread+' 篇未读';
 $m('#magazineStatus').textContent=(statusM.enabled?'每天北京时间 '+String(statusM.hour).padStart(2,'0')+':00 选读一篇':'栏目尚未启用')+(statusM.running?' · 正在读刊并准备讲解':'');
 const r=statusM.run;$m('#magazineNotice').hidden=!(r&&['blocked','interrupted'].includes(r.state));
 if(r&&['blocked','interrupted'].includes(r.state))$m('#magazineNotice').innerHTML='<p>今天的讲解尚未完成；下方保留最近一期，日期以文章为准。</p><details><summary>查看处理状态</summary><p>'+escm(r.detail)+'</p></details><button id="magazineRetry" class="more">重试今日选读</button>';
}
function deliveryText(k){if(k?.state==='bundled')return '待纳入每日 Kindle 合刊 · 次日 '+String(k.hour??7).padStart(2,'0')+':00';if(k?.bundle_day)return k.state==='accepted'?'已随合刊提交 Kindle · 邮件服务器已接受':k.state==='uncertain'?'合刊发送结果待核对，已停止重发':k.state==='error'?'合刊发送未完成，保留待重试':'已纳入 Kindle 合刊 · 正在处理';return ({pending:'等待自动发送 Kindle',queued:'Kindle 排队中',preparing:'正在生成 Kindle 文档',sending:'正在发送 Kindle',accepted:'已提交 Kindle · 邮件服务器已接受',uncertain:'Kindle 发送结果待核对，已停止重发',error:'Kindle 发送未完成',unconfigured:'Kindle 尚未配置'})[k?.state]||'Kindle 待处理'}
function flomoButton(a,kind){const f=a.flomo?.[kind]||{},saved=f.state==='saved',busy=f.state==='sending';return '<div class="magazine-flomo"><button class="more" data-m-flomo="'+kind+'" aria-label="'+(kind==='summary'?'AI 总结':'精校原文')+'存到 Flomo" '+(saved||busy?'disabled':'')+'>'+(saved?'已存到 Flomo ✓':busy?'正在保存…':f.state==='uncertain'?'核验 Flomo 保存状态':'存到 Flomo ＋')+'</button><span>'+(f.total>1?'分段归档 '+f.saved+' / '+f.total:'')+'</span>'+(kind==='original'?'<span>长文将分段完整保存</span>':'')+'</div>'}
function render(a){
 currentArticle=a;
 const p=a.proof_report||{},ready=a.content_state==='ready';
 const summaryNote=p.summary?.engine==='steipete/summarize'?'<p class="media-note">Summarize 试验版 · 基于完整精校原文 · DeepSeek · 已通过 AI 原文核验</p>':'';
 const comparison=p.summary?.previous_body?'<details class="magazine-flags"><summary>对比旧版简短总结</summary><div class="magazine-prose">'+escm(p.summary.previous_body).replace(/^## (.+)$/gm,'<h3>$1</h3>')+'</div></details>':'';
 const proofInfo=ready?'<p class="magazine-proof">全文保守精校 · 已审阅 '+p.reviewed+' / '+p.paragraphs+' 段 · '+p.edit_count+' 处修改 · '+p.flag_count+' 处待核对</p>':'<p class="magazine-proof">这篇选读的原文尚待精校，以下为此前讲解。</p>';
 const original=ready?'<section class="magazine-original"><h3>原文 · 保守精校版</h3><p class="media-note">保留原作者文字；AI 逐段审阅，非权威版本对校。文字层不包含原刊图片及图表。</p><div class="magazine-prose" id="magazineOriginal">'+escm(a.original).replace(/^#{1,3} (.+)$/gm,'<h4>$1</h4>')+'</div>'+flomoButton(a,'original')+'</section>':'';
 const flags=p.flags?.length?'<details class="magazine-flags"><summary>查看待核对项（'+p.flags.length+'）</summary>'+p.flags.map(f=>'<p>第 '+f.pid+' 段：'+escm(f.quote)+'<br>'+escm(f.note)+'</p>').join('')+'</details>':'';

 $m('#magazineMore').hidden=true;
 $m('#magazineBody').innerHTML='<article class="magazine-article"><div class="eyebrow">'+escm(a.topic)+' · 选读于 '+escm(a.day)+'</div><h2>'+escm(a.article_title)+'</h2><div class="meta"><span>'+escm(a.issue_title)+'</span>'+(a.author?'<span>原文作者：'+escm(a.author)+'</span>':'')+'<span>'+ (a.read_at?'已读':'未读')+'</span></div><p class="magazine-lede">'+escm(a.lede)+'</p><div class="magazine-prose">'+'<h3>AI 总结与讲解</h3>'+summaryNote+escm(a.body).replace(/^#{1,3} (.+)$/gm,'<h3>$1</h3>').replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>')+'</div>'+flomoButton(a,'summary')+comparison+proofInfo+flags+original+'<div class="magazine-actions"><button id="magazineMark" class="primary">'+(a.read_at?'恢复未读':'标为已读 ✓')+'</button><span id="magazineKindle">'+escm(deliveryText(a.kindle))+'</span>'+(a.kindle?.state==='error'&&!a.kindle?.bundle_day?'<button id="magazineKindleRetry" class="more">重试发送 Kindle</button>':'')+'</div></article>';
 $m('#magazineMark').onclick=()=>run(async()=>{const b=$m('#magazineMark'),before=a.read_at;b.disabled=true;b.textContent='正在保存…';try{await call('read',{day:a.day,read:!before});a.read_at=before?null:new Date().toISOString();render(a);await refresh()}catch(e){b.disabled=false;b.textContent=before?'恢复未读':'标为已读 ✓';throw e}});
}
async function load(more=false){
 const n=++sequence;$m('#magazineFilters').hidden=mode!=='archive';pane.querySelectorAll('[data-m-mode]').forEach(b=>b.classList.toggle('active',b.dataset.mMode===mode));
 if(mode==='latest'){
  if(!statusM.latest_day){$m('#magazineBody').innerHTML='<div class="magazine-empty"><h2>第一篇讲解正在准备。</h2><p>每天一篇，从原刊里挑出值得细读的故事与观察。</p></div>';$m('#magazineMore').hidden=true;return}
  const a=await call('item/'+statusM.latest_day);if(n===sequence)render(a);return;
 }
 const d=await call('list?'+new URLSearchParams({state,offset:more?entries.length:0}));if(n!==sequence)return;entries=more?entries.concat(d.items):d.items;
 $m('#magazineBody').innerHTML=entries.map(a=>'<article class="story"><span class="number">✧</span><div><h2><button data-m-open="'+escm(a.day)+'">'+escm(a.article_title)+'</button></h2><div class="meta"><span>'+escm(a.issue_title)+'</span><time>'+escm(a.day)+'</time><span>'+(a.read_at?'已读':'未读')+'</span></div></div></article>').join('')||'<div class="empty">这里暂时没有讲解。</div>';
 $m('#magazineMore').hidden=entries.length>=d.total;
}
pane.addEventListener('click',e=>{
 const b=e.target.closest('button');if(!b)return;
 if(b.dataset.mMode){mode=b.dataset.mMode;run(()=>load())}
 else if(b.dataset.mOpen)run(async()=>{const n=++sequence,a=await call('item/'+b.dataset.mOpen);if(n===sequence)render(a)});
 else if(b.dataset.mFlomo)run(async()=>{const a=currentArticle,kind=b.dataset.mFlomo;b.disabled=true;b.textContent='正在保存…';try{await call('flomo',{day:a.day,kind});const updated=await call('item/'+a.day);if(currentArticle?.day===a.day)render(updated);toast('已加入 Flomo 保存队列')}catch(e){b.disabled=false;b.textContent='存到 Flomo ＋';throw e}});
 else if(b.id==='magazineKindleRetry')run(async()=>{b.disabled=true;await call('kindle',{day:currentArticle.day});const a=await call('item/'+currentArticle.day);render(a)});
 else if(b.id==='magazineRetry')run(async()=>{b.disabled=true;try{const d=await call('action',{});job=d.job_id;await refresh();toast('已开始准备今日选读')}finally{b.disabled=false}});
});
$m('#magazineRefresh').onclick=()=>run(async()=>{await refresh();await load()});$m('#magazineMore').onclick=()=>run(()=>load(true));$m('#magazineReadFilter').onchange=e=>{state=e.target.value;run(()=>load())};
window.addEventListener('hub-view',e=>{active=e.detail.view==='magazine';pane.hidden=!active;if(active)run(async()=>{await refresh();await load()})});
setInterval(()=>{if(!active||document.visibilityState!=='visible')return;run(async()=>{if(job){const d=await call('job/'+job);if(d.state==='running')return;job=null;if(d.state==='error')toast(d.error);await refresh();await load()}else{const previous=statusM?.latest_day;await refresh();if(previous!==statusM.latest_day)await load();else if(currentArticle&&$m('#magazineKindle')){const a=await call('item/'+currentArticle.day);$m('#magazineKindle').textContent=deliveryText(a.kindle);for(const b of pane.querySelectorAll('[data-m-flomo]')){const kind=b.dataset.mFlomo,old=currentArticle.flomo?.[kind],f=a.flomo?.[kind];if(JSON.stringify(old)!==JSON.stringify(f))b.parentElement.outerHTML=flomoButton(a,kind)}currentArticle.flomo=a.flomo}}})},10000);
})();
