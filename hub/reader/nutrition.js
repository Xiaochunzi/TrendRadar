/* New nutrition editions only. Personal reading and automatic archive are independent. */
(()=>{
const $n=s=>document.querySelector(s),escn=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const rich=s=>escn(s).replace(/\*\*(.+?)\*\*/g,'<strong>$1</strong>');
const topics=['全部主题','训练营养','日常饮食','补充剂','体重与代谢'];
let active=false,statusN=null,selected=null,mode='latest',category='',state='unread',entries=[],job=null,sequence=0;
const pane=document.createElement('section');pane.id='nutritionPane';pane.className='media-shell';pane.hidden=true;
pane.innerHTML=`<div class="media-heading"><div><div class="eyebrow">NUTRITION · ONE QUESTION A DAY</div><h1>今天，读懂一个营养问题。</h1><p>每天一篇，有足够证据才更新。为关注训练、饮食与长期健康的你而选。</p></div><div class="media-stats" id="nutritionCount"></div></div>
<div id="nutritionStatus" class="media-status"></div><div class="nutrition-toolbar"><div class="tabs"><button data-n-mode="latest" class="active">最新一期</button><button data-n-mode="archive">往期阅读</button></div><button id="nutritionRefresh" class="more">刷新 ↻</button></div>
<div class="nutrition-filters" id="nutritionFilters" hidden><div class="report-tracks">${topics.map((t,i)=>`<button data-n-topic="${i?t:''}" class="${i?'':'active'}">${t}</button>`).join('')}</div><div class="report-controls"><select id="nutritionReadFilter" aria-label="营养阅读状态"><option value="unread">我还没读</option><option value="read">我已读过</option><option value="saved">已存 Flomo</option><option value="all">全部状态</option></select><input id="nutritionSearch" type="search" placeholder="搜索问题或干预主题" aria-label="搜索营养文章"></div></div>
<div id="nutritionToday" class="nutrition-today" hidden></div><div id="nutritionBody" aria-live="polite"></div><p><button id="nutritionMore" class="more" hidden>更多往期 ↓</button></p>
<p class="media-note">历史已归档内容保持原样，这里只收录启用后的新文章。文献的研究人群与结论适用范围见正文；有用药或疾病相关问题时，请与专业人员讨论。</p>
<dialog id="nutritionEvidence"><div class="dialog-head"><button class="close" id="nutritionCloseEvidence" aria-label="关闭营养证据">×</button><div class="eyebrow">SOURCE · CHECK · LIMITS</div><h2>这篇文章的证据</h2></div><div class="dialog-content" id="nutritionEvidenceBody"></div></dialog>`;
$n('#creatorViews').after(pane);
const call=(path,data)=>api('nutrition/'+path,data);
async function run(fn){try{await fn()}catch(e){toast(e.message)}}
async function refresh(){statusN=await call('status');$n('#nutritionCount').textContent=statusN.unread+' 篇未读';job=statusN.running?.id||job;
const s=statusN;let text=s.enabled?`每天北京时间 ${String(s.hour).padStart(2,'0')}:00 更新`:'营养阅读正在接入';
if(s.today<s.start_date)text+=` · 从 ${s.start_date} 开始`;
if(s.running)text+=' · 正在检索与核验论文';
text+=' · '+(s.auto_flomo?'新文章自动存 Flomo':'手动存 Flomo');$n('#nutritionStatus').textContent=text;
$n('#nutritionToday').hidden=!(s.run&&['blocked','interrupted'].includes(s.run.state));if(s.run&&['blocked','interrupted'].includes(s.run.state))$n('#nutritionToday').innerHTML=`<div>${s.run.state==='blocked'?'今天暂无符合标准的新内容。上一期保留如下，日期以文章为准。':'本期核验中断，记录已保留，等待恢复。'}</div><details><summary>查看本期状态</summary><p>${escn(s.run.detail)}</p></details>`;}
async function load(more=false){const n=++sequence;$n('#nutritionFilters').hidden=mode!=='archive';pane.querySelectorAll('[data-n-mode]').forEach(b=>b.classList.toggle('active',b.dataset.nMode===mode));pane.querySelectorAll('[data-n-topic]').forEach(b=>b.classList.toggle('active',b.dataset.nTopic===category));
if(mode==='latest'){
 if(!statusN.latest_day){$n('#nutritionBody').innerHTML=`<div class="nutrition-empty"><div class="eyebrow">A FRESH START</div><h2>下一篇好内容，值得等。</h2><p>${statusN.today<statusN.start_date?'首期将从 '+escn(statusN.start_date)+' 早上 7 点开始筛选。':'目前还没有通过全文核验的新文章。'}</p><p>每天最多一篇；证据不足就留白。之前的营养笔记继续留在你的 Flomo。</p></div>`;$n('#nutritionMore').hidden=true;return}
 const a=await call('item/'+statusN.latest_day);if(n!==sequence)return;selected=a;renderArticle(a);return;
}
const q=new URLSearchParams({state,category,search:$n('#nutritionSearch').value,offset:more?entries.length:0});const d=await call('list?'+q);if(n!==sequence)return;entries=more?entries.concat(d.items):d.items;
$n('#nutritionBody').innerHTML=entries.map(a=>`<article class="story"><span class="number">✧</span><div><h2><button data-n-open="${a.day}">${escn(a.title)}</button></h2><div class="meta"><span class="source">${escn(a.category)}</span><time>${a.day}</time><span>${escn(a.quality)}证据 · ${escn(a.quality_basis)}</span>${a.read_at?'<span>我已读过</span>':''}<span>${a.flomo_state==='saved'?'已存 Flomo':'待归档'}</span></div><div class="actions"><button data-n-open="${a.day}">阅读全文 →</button></div></div></article>`).join('')||'<div class="empty">这里没有符合筛选的文章。</div>';$n('#nutritionMore').hidden=entries.length>=d.total;
}
function renderArticle(a){selected=a;$n('#nutritionMore').hidden=true;
$n('#nutritionBody').innerHTML=`<article class="nutrition-article" data-audio-day="${escn(a.day)}"><div class="eyebrow">${escn(a.category)} · ${a.day}</div><h2>${escn(a.title)}</h2><div class="meta"><span>${escn(a.quality)}证据（${escn(a.quality_basis)}，针对主要结局）</span><span>${a.read_at?'我已读过':'待阅读'}</span><span>${a.flomo_state==='saved'?'已存 Flomo ✓':'待归档'}</span></div><div class="nutrition-prose">${rich(a.body)}</div><div class="nutrition-actions"><a href="${escn(a.paper.url)}" target="_blank" rel="noopener noreferrer">打开论文 ↗</a><a href="${escn(a.paper.fulltext_url)}" target="_blank" rel="noopener noreferrer">开放全文 ↗</a><button id="nutritionShowEvidence">查看证据</button>${a.flomo_state==='saved'&&a.flomo_url?`<a href="${escn(a.flomo_url)}" target="_blank" rel="noopener noreferrer">查看 Flomo ↗</a>`:a.flomo_state!=='saved'?'<button id="nutritionSave">核验／补存 Flomo</button>':''}<button id="nutritionMark" class="primary">${a.read_at?'恢复未读':'标为已读 ✓'}</button></div>${a.archive_error?`<p class="notice">${escn(a.archive_error)}</p>`:''}</article>`;
$n('#nutritionShowEvidence').onclick=showEvidence;$n('#nutritionMark').onclick=()=>run(async()=>{await call('read',{day:a.day,read:!a.read_at});await refresh();const updated=await call('item/'+a.day);renderArticle(updated);toast(a.read_at?'已恢复未读':'已标为你读过')});
if($n('#nutritionSave'))$n('#nutritionSave').onclick=()=>run(async()=>{const d=await call('action',{action:'archive',day:a.day});job=d.job_id;toast('已开始核验归档，不会重复创建笔记')});
}
function showEvidence(){const a=selected,v=a.verification,assessment=a.evidence.assessment;
$n('#nutritionEvidenceBody').innerHTML=`<div class="nutrition-evidence-meta"><p><strong>${escn(a.paper.title)}</strong></p><p>${escn(a.paper.journal)} · ${escn(a.paper.published)}</p><p>DOI：${escn(a.doi)}<br>PMID：${escn(a.paper.pmid)}<br>PMCID：${escn(a.paper.pmcid)}</p><p>题录核对：${escn((v.identity_sources||[]).join(' / '))}<br>正文文字：${v.chars} 字符</p><p><strong>适用范围</strong><br>${escn(assessment.population_note)}</p><p><strong>评级依据</strong><br>${escn(assessment.quality_reason)}</p><p><strong>局限</strong><br>${escn(typeof assessment.limitations==='string'?assessment.limitations:JSON.stringify(assessment.limitations))}</p></div><h3>可匹配原文的引用</h3>${a.evidence.quotes.map(q=>`<div class="nutrition-quote"><p>${escn(q.claim)}</p><p lang="en">${escn(q.quote)}</p><small>正文分段 ${q.chunk} · ${escn(q.kind)}</small></div>`).join('')}`;
$n('#nutritionEvidence').showModal();}
pane.addEventListener('click',e=>{const b=e.target.closest('button');if(!b)return;const d=b.dataset;if(d.nMode){mode=d.nMode;run(()=>load())}else if(d.nTopic!==undefined){category=d.nTopic;run(()=>load())}else if(d.nOpen)run(async()=>{const a=await call('item/'+d.nOpen);renderArticle(a)})});
$n('#nutritionRefresh').onclick=()=>run(async()=>{await refresh();await load()});$n('#nutritionMore').onclick=()=>run(()=>load(true));$n('#nutritionReadFilter').onchange=()=>{state=$n('#nutritionReadFilter').value;run(()=>load())};let timer;$n('#nutritionSearch').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>run(()=>load()),250)};$n('#nutritionCloseEvidence').onclick=()=>$n('#nutritionEvidence').close();
window.addEventListener('hub-view',e=>{active=e.detail.view==='nutrition';pane.hidden=!active;if(active)run(async()=>{await refresh();await load()})});
setInterval(()=>{if(!active||document.visibilityState!=='visible')return;run(async()=>{if(job){const d=await call('job/'+job);if(d.state!=='running'){job=null;if(d.state==='error')toast(d.error);await refresh();await load()}}else{const previous=statusN?.latest_day;await refresh();if(previous!==statusN.latest_day)await load()}})},10000);
})();
