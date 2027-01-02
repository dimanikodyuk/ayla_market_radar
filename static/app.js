'use strict';
const $=id=>document.getElementById(id), esc=x=>String(x??'—').replace(/[&<>"']/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
const fmt=(x,n=2)=>x==null?'—':Number(x).toLocaleString('uk-UA',{maximumFractionDigits:n});
const time=x=>x?new Date(x*1000).toLocaleString('uk-UA',{timeZone:'Europe/Kyiv',hour12:false}):'—';
const percent=x=>x==null?'—':`<span class="${x>0?'up':x<0?'down':''}">${x>0?'+':''}${fmt(x)}%</span>`;
const types={volume:'Сплеск обсягу',impulse:'Ціновий імпульс',squeeze:'Стиснення волатильності',oi:'Сплеск OI',imbalance:'Дисбаланс BBO',divergence:'Розбіжність із BTC',volume_div:'Розбіжність ціни й обсягу',spread:'Аномальний спред',funding:'Аномальний funding',combined:'Комбінація'};
const names={overview:'Огляд ринку',events:'Радар аномалій',research:'Дослідження',heatmap:'Теплові карти',chart:'Графіки',lab:'Лабораторія гіпотез',reverse:'Reverse Strategy Lab',regime:'Market Regime',ranking:'Рейтинг монет',intelligence:'Signal Intelligence',strategies:'Multi-Strategy Paper',risk:'Risk & Exit Lab',paper:'Paper Trading',diag:'Діагностика',settings:'Налаштування'};
let tab='overview', busy=false, chartData=null, heatData=null, heatSelected=null, strategyData=null;
async function api(path){const r=await fetch('/api/'+path,{cache:'no-store'});if(!r.ok)throw Error('HTTP '+r.status);return r.json()}
function table(headers,rows){return rows.length?`<div class="tablewrap"><table><thead><tr>${headers.map(x=>'<th>'+esc(x)+'</th>').join('')}</tr></thead><tbody>${rows.map(r=>'<tr>'+r.map(x=>'<td>'+x+'</td>').join('')+'</tr>').join('')}</tbody></table></div>`:'<div class="empty">Поки немає даних. Сканер накопичує статистику.</div>'}
function eventTable(rows){return table(['Час (Київ)','Монета','Аномалія','Оцінка','Напрям','Ціна','Режим','Intelligence','1хв','5хв','15хв','30хв','1год','4год','Деталі'],rows.map(e=>[esc(time(e.ts)),`<button class="secondary symbol-link" data-symbol="${esc(e.symbol)}">${esc(e.symbol)}</button>`,esc(types[e.kind]||e.kind),`<span class="score"><i style="width:${Math.max(0,Math.min(100,e.score))/3}px"></i>${e.score}</span>`,e.direction===1?'<span class="up">↑</span>':e.direction===-1?'<span class="down">↓</span>':'—',esc(fmt(e.price,8)),esc(regimeLabel(e.context?.regime)),e.context?.intel_score==null?'—':fmt(e.context.intel_score,1)+' / N '+e.context.intel_n,...[1,5,15,30,60,240].map(h=>{let o=e.outcomes.find(x=>x.horizon===h);return o?.status==='ok'?percent(o.ret):o?.status==='missing'?'Немає даних':'…'}),`<details><summary>Метрики</summary><div style="white-space:normal;max-width:220px">${esc(JSON.stringify(e.detail))}</div></details>`]))}
function researchTable(rows){return table(['Аномалія','Горизонт, хв','N всього','Готові','Очікують','Пропуски','Сер. рух','Сер. |рух|','N напрямних','Gross середнє','Витрати','Net середнє','Win rate'],rows.map(r=>[esc(types[r.kind]),r.horizon,r.n,r.completed,r.pending,r.missing,percent(r.avg_return),percent(r.avg_move),r.directional_n,percent(r.avg_gross),percent(r.avg_cost),percent(r.avg_net),percent(r.win_pct)]))}
const keyNames={version:'Версія',mode:'Режим',ws_connected:'WebSocket підключено',seeding:'Завантаження історії',symbols:'Монет',ready_symbols:'Історія готова',last_ws:'Останнє WS повідомлення',last_closed:'Остання закрита свічка',ticker_at:'Оновлення тікерів',uptime:'Час роботи, сек',requests:'REST запити',failures:'REST помилки',reconnects:'Перепідключення',backfilled:'Завантажено свічок',telegram_sent:'Telegram повідомлення',db_bytes:'База, байт',queue:'Черга',retention_days:'Свічки, днів',event_retention_days:'Події, днів',events24:'Подій за 24 год',strong24:'Сильних за 24 год',completed:'Готові результати',pending:'Очікують',disk_free_bytes:'Вільно на диску, байт',platform:'ОС',peak_rss_mb:'Пік RAM, МБ',cpu_temp_c:'Температура CPU, °C',recovery_jobs:'Монет із відсутніми цілями',recovery_active:'Відновлюється монета',recovery_requests:'Запитів відновлення',recovery_rows:'Свічок відновлено',recovery_deferred:'Відкладені монети',recovery_last:'Останнє відновлення',last_outage_gap_sec:'Остання пауза процесу, сек',startup_data_gap_sec:'Вік останньої свічки при старті, сек',overdue_outcomes:'Прострочені виміри',overdue_paper:'Прострочені Paper',missing_outcomes:'Недоступні виміри',missing_paper:'Недоступні Paper'};
function vals(obj){return '<div class="keyvalues">'+Object.entries(obj).filter(([k])=>k!=='errors').map(([k,v])=>`<div><span>${esc(keyNames[k]||k)}</span>${esc(['last_ws','last_closed','ticker_at','recovery_last'].includes(k)?time(v):typeof v==='boolean'?(v?'Так':'Ні'):v)}</div>`).join('')+'</div>'}
function status(s){let el=$('status');el.textContent=s.mode==='demo'?'DEMO · штучні дані':s.seeding?'Завантаження історії':s.ws_connected && Date.now()/1000-s.last_ws<90?'● LIVE · Public':'● Немає потоку';el.classList.toggle('bad',s.mode!=='demo'&&!s.ws_connected)}
async function load(){
 if(busy)return;busy=true;const active=tab;
 try{
 let s=await api('overview');status(s);
 if(active!==tab)return;
 if(tab==='overview'){
  $('kpis').innerHTML=[['Монети під наглядом',s.symbols,`Готові: ${s.ready_symbols}`],['Аномалії за 24 год',s.events24,'Усі типи'],['Сильні аномалії',s.strong24,'Оцінка ≥ 85'],['Готові виміри',s.completed,`Очікують: ${s.pending}`]].map(x=>`<div class="kpi"><div class="label">${x[0]}</div><strong>${fmt(x[1],0)}</strong><small>${x[2]}</small></div>`).join('');
  $('coverage').innerHTML=`<div class="muted">${s.ready_symbols} із ${s.symbols} монет мають історію (≥31 свічка) · Остання свічка: ${esc(time(s.last_closed))}</div><div class="track"><i style="width:${s.symbols?100*s.ready_symbols/s.symbols:0}%"></i></div>`;
  $('recent').innerHTML=eventTable(await api('events?limit=12'));
 }else if(tab==='events'){const q=new URLSearchParams({limit:'200',symbol:$('filter-symbol').value.trim(),kind:$('filter-kind').value,score:String(Math.min(100,Math.max(0,Number($('filter-score').value)||0)))});$('event-list').innerHTML=eventTable(await api('events?'+q))}
 else if(tab==='research'){let r=await api('research');let h=Number($('research-h').value);$('research-table').innerHTML=researchTable(r.filter(x=>!h||x.horizon===h))}
 else if(tab==='lab'){let r=await api('research');$('lab-table').innerHTML=researchTable(r.filter(x=>x.directional_n>=Math.max(1,Number($('lab-n').value)||30)).sort((a,b)=>b.avg_net-a.avg_net))}
 else if(tab==='heatmap'){const q=new URLSearchParams({days:$('heat-days').value,kind:$('heat-kind').value,symbol:$('heat-symbol').value.trim(),score:String(Math.min(100,Math.max(0,Number($('heat-score').value)||0))),horizon:$('heat-h').value});heatData=await api('heatmap?'+q);$('heat-download').href='/api/heatmap?'+q;drawHeat()}
 else if(['reverse','regime','ranking'].includes(tab)){await loadComparison(tab)}
 else if(tab==='intelligence'){const d=await api('intelligence');$('intel-note').textContent='Період '+d.days+' днів · Горизонт '+d.horizon+' хв · Станом на '+time(d.asof);$('intel-table').innerHTML=table(['Аномалія','Режим','N','Net','Реверс Net','Оцінка','Реверс оцінка'],d.stats.map(r=>[esc(types[r.kind]),esc(r.regime==='all'?'Усі':regimeLabel(r.regime)),r.n,percent(r.avg_net),percent(r.reverse_net),fmt(r.rating,1),fmt(r.reverse_rating,1)]));$('intel-recent').innerHTML=table(['Час','Монета','Тип','Режим','N','Оцінка','Реверс','Джерело'],d.recent.map(r=>[esc(time(r.ts)),esc(r.symbol),esc(types[r.kind]),esc(regimeLabel(r.regime)),r.intel_n,fmt(r.intel_score,1),fmt(r.intel_reverse_score,1),esc(({regime:'Режим',global:'Тип',none:'Немає'})[r.intel_source]||r.intel_source)]))}
 else if(tab==='risk'){await loadRisk()}
 else if(tab==='strategies'){strategyData=await api('strategies');drawStrategies()}
 else if(tab==='chart'){let syms=await api('symbols');let sel=$('chart-symbol'),old=sel.value;sel.innerHTML=syms.map(x=>`<option value="${esc(x.symbol)}">${esc(x.symbol)}</option>`).join('');if(syms.some(x=>x.symbol===old))sel.value=old;if(sel.value){chartData=await api('chart/'+encodeURIComponent(sel.value)+'?limit='+$('chart-limit').value);draw();$('chart-events').innerHTML=eventTable(chartData.events.filter(e=>e.ts>=chartData.candles[0]?.ts).slice(0,30))}else{$('chart-caption').textContent='Очікуємо список монет';chartData=null;draw()}}
 else if(tab==='paper'){let p=await api('paper');$('paper-kpis').innerHTML=[['Баланс',p.balance],['PnL',p.realized_pnl],['Доступно',p.available],['Зарезервовано',p.reserved]].map(([k,v])=>`<div class="kpi"><div class="label">${k}</div><strong>${fmt(v)} $</strong></div>`).join('');$('paper-summary').textContent='Gross: '+fmt(p.gross_pnl)+' $ · Витрати: '+fmt(p.costs)+' $ · Win rate: '+(p.closed?fmt(p.wins/p.closed*100)+'%':'—')+' · Прострочені: '+p.overdue+' · Недоступні: '+p.missing;$('paper-table').innerHTML=table(['Вхід (Київ)','Монета','Тип','Напрям','Номінал $','Вхід','Вихід','Статус','PnL $'],p.trades.map(t=>[esc(time(t.ts)),esc(t.symbol),esc(types[t.kind]),t.side===1?'Long':'Short',fmt(t.notional),fmt(t.entry,8),fmt(t.exit,8),({open:'Відкрита',closed:'Закрита',missing:'Немає даних'})[t.status],fmt(t.pnl)]));drawEquity(p)}
 else if(tab==='diag'){let d=await api('diagnostics');$('diag-table').innerHTML=vals(d);$('errors').innerHTML=table(['Час','Модуль','Повідомлення'],d.errors.map(e=>[esc(time(e.ts)),esc(e.where),esc(e.message)]))}
 else if(tab==='settings'){let c=await api('config');$('settings-table').innerHTML=vals({...c.config,Telegram:c.telegram_configured?'Налаштовано':'Не налаштовано'})}
 $('notice').textContent='';
 }catch(e){$('notice').textContent='Не вдалося отримати дані: '+e.message+' · повторимо автоматично.'}finally{busy=false;if(active!==tab)load()}
}
function draw(){
 const cv=$('candles'),w=cv.clientWidth,h=cv.clientHeight,dpr=devicePixelRatio||1;if(!w||!h)return;cv.width=w*dpr;cv.height=h*dpr;const x=cv.getContext('2d');x.scale(dpr,dpr);const data=chartData?.candles||[];x.clearRect(0,0,w,h);if(!data.length)return;
 const left=12,right=76,top=15,bottom=h*.73,span=Math.max(1,data.at(-1).ts-data[0].ts),hi=Math.max(...data.map(k=>k.h)),lo=Math.min(...data.map(k=>k.l)),range=hi-lo||hi*.001||1,maxq=Math.max(...data.map(k=>k.q),1),px=t=>left+(t-data[0].ts)/span*(w-left-right-8),py=p=>top+(hi-p)/range*(bottom-top-14),bw=Math.max(1,Math.min(9,(w-left-right)/data.length*.7));x.font='10px system-ui';x.textBaseline='middle';
 for(let i=0;i<5;i++){let y=top+(bottom-top-14)*i/4;x.strokeStyle='#26384a';x.beginPath();x.moveTo(left,y);x.lineTo(w-right,y);x.stroke();x.fillStyle='#94a5bb';x.fillText(fmt(hi-range*i/4,6),w-right+5,y)}
 const markers=new Set(chartData.events.map(e=>e.ts));for(const k of data){let xx=px(k.ts),color=k.c>=k.o?'#45d6a4':'#ff788a';x.strokeStyle=color;x.fillStyle=color;x.beginPath();x.moveTo(xx,py(k.h));x.lineTo(xx,py(k.l));x.stroke();x.fillRect(xx-bw/2,Math.min(py(k.o),py(k.c)),bw,Math.max(1,Math.abs(py(k.o)-py(k.c))));x.globalAlpha=.45;x.fillRect(xx-bw/2,h-24-k.q/maxq*(h-bottom-30),bw,k.q/maxq*(h-bottom-30));x.globalAlpha=1;if(markers.has(k.ts)){x.fillStyle='#f5c46a';let yy=Math.max(6,py(k.h)-7);x.beginPath();x.moveTo(xx,yy-4);x.lineTo(xx+4,yy);x.lineTo(xx,yy+4);x.lineTo(xx-4,yy);x.fill()}}
 for(let i=0;i<4;i++){let k=data[Math.round(i*(data.length-1)/3)];x.fillStyle='#91a2b9';x.fillText(new Date(k.ts*1000).toLocaleTimeString('uk-UA',{timeZone:'Europe/Kyiv',hour:'2-digit',minute:'2-digit'}),Math.min(w-right-28,px(k.ts)),h-10)}
 $('chart-caption').textContent=`${data[0].symbol} · 1 хв · ${data.length} закритих свічок · Ціна ${fmt(data.at(-1).c,8)} · ${time(data.at(-1).ts)}`;
}
function go(t){tab=t;document.querySelectorAll('.page').forEach(x=>x.classList.toggle('hidden',x.id!==t));document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('active',x.dataset.tab===t));$('heading').textContent=names[t];load()}
document.addEventListener('click',async e=>{let b=e.target.closest('button');if(!b)return;if(b.dataset.tab)go(b.dataset.tab);if(b.dataset.go)go(b.dataset.go);if(b.dataset.symbol){let sym=b.dataset.symbol;go('chart');while(busy)await new Promise(r=>setTimeout(r,80));$('chart-symbol').value=sym;load()}});
for(const [k,v] of Object.entries(types)){$('filter-kind').add(new Option(v,k));$('heat-kind').add(new Option(v,k))}
$('heat-apply').onclick=load;for(const id of ['heat-days','heat-kind','heat-h','heat-score'])$(id).onchange=load;for(const id of ['heat-metric','heat-min'])$(id).onchange=drawHeat;$('refresh').onclick=load;$('apply-filter').onclick=load;for(const id of ['research-h','chart-symbol','chart-limit','lab-n'])$(id).onchange=load;
window.addEventListener('resize',()=>{if(tab==='chart')draw();if(tab==='strategies')drawStrategyDetail()});let refreshTicks=0;setInterval(()=>{refreshTicks++;if(!['reverse','ranking','regime','intelligence','strategies','risk'].includes(tab)||refreshTicks%4===0)load()},15000);setInterval(()=>{$('clock').textContent=time(Date.now()/1000)},1000);load();

function drawEquity(p,canvas='equity'){let cv=$(canvas),w=cv.clientWidth,h=cv.clientHeight,dpr=devicePixelRatio||1;if(!w||!h)return;cv.width=w*dpr;cv.height=h*dpr;let x=cv.getContext('2d');x.scale(dpr,dpr);let arr=[p.equity_start??p.capital,...p.equity.map(e=>e.balance)],hi=Math.max(...arr)+.01,lo=Math.min(...arr)-.01;let px=i=>25+i/Math.max(1,arr.length-1)*(w-95),py=v=>20+(hi-v)/(hi-lo)*(h-40);x.font='11px system-ui';for(let i=0;i<5;i++){let y=20+(h-40)*i/4;x.strokeStyle='#26384a';x.beginPath();x.moveTo(25,y);x.lineTo(w-70,y);x.stroke();x.fillStyle='#91a2b9';x.fillText(fmt(hi-(hi-lo)*i/4),w-65,y)}x.beginPath();x.strokeStyle='#45d6a4';x.lineWidth=2;arr.forEach((v,i)=>i?x.lineTo(px(i),py(v)):x.moveTo(px(i),py(v)));x.stroke();x.fillStyle='#45d6a4';x.beginPath();x.arc(px(arr.length-1),py(arr.at(-1)),3,0,Math.PI*2);x.fill()}

const heatDays=['Пн','Вт','Ср','Чт','Пт','Сб','Нд'];
function drawHeat(){
 if(!heatData)return;
 const metric=$('heat-metric').value,min=Math.max(1,Number($('heat-min').value)||20);
 const resultMetric=['avg_net','win_pct','avg_move'].includes(metric);
 const isPct=['avg_net','win_pct','avg_move'].includes(metric);
 const sample=c=>metric==='avg_move'?c.completed:c.directional_n;
 const valid=c=>c[metric]!=null&&(!resultMetric||sample(c)>=min)&&(metric!=='events'||c.events>0||c.scans>0);
 const max=Math.max(.001,...heatData.cells.filter(valid).map(c=>Math.abs(c[metric]??0)));
 const label=$('heat-metric').selectedOptions[0].text;
 const total=heatData.cells.reduce((a,c)=>a+c.events,0),scans=heatData.cells.reduce((a,c)=>a+c.scans,0);
 $('heat-note').textContent=label+' · '+time(heatData.start)+' – '+time(heatData.end)+' · '+fmt(total,0)+' подій · '+fmt(scans,0)+' зафіксованих монето-хвилин. '+(heatData.tracked_from?'Облік покриття з '+time(heatData.tracked_from)+'.':'Облік покриття ще накопичується.');
 const bgcolor=c=>!valid(c)?'#182332':metric==='avg_net'?(c[metric]>=0?'rgba(23,155,105,'+(.14+.86*Math.abs(c[metric])/max)+')':'rgba(196,57,75,'+(.14+.86*Math.abs(c[metric])/max)+')'): 'rgba(23,128,175,'+(.10+.90*Math.abs(c[metric])/max)+')';
 let html='<div></div>'+Array.from({length:24},(_,h)=>'<div class="heat-head">'+String(h).padStart(2,'0')+'</div>').join('');
 for(let d=0;d<7;d++){html+='<div class="heat-day">'+heatDays[d]+'</div>';for(let h=0;h<24;h++){const c=heatData.cells[d*24+h];let v=valid(c)?fmt(c[metric],['events','scans'].includes(metric)?0:2)+(isPct?'%':''):'—';const title=heatDays[d]+' '+String(h).padStart(2,'0')+':00 · '+label+': '+v+' · N напрямних '+c.directional_n+' · подій '+c.events+' · сканувань '+c.scans;html+='<button class="heat-cell" style="background:'+bgcolor(c)+'" data-heat="'+(d*24+h)+'" title="'+esc(title)+'" aria-label="'+esc(title)+'">'+esc(v)+'</button>'}}
 $('heat-grid').innerHTML=html;
 $('heat-legend').innerHTML=metric==='avg_net'?'<span><i class="heat-swatch" style="background:#c4394b"></i>Збитковий Net</span><span><i class="heat-swatch" style="background:#179b69"></i>Позитивний Net</span><span><i class="heat-swatch" style="background:#182332"></i>Мало даних</span>':'<span><i class="heat-swatch" style="background:#1780af"></i>Більше / яскравіше</span><span><i class="heat-swatch" style="background:#182332"></i>Немає даних / мала вибірка</span>';
 if(heatSelected!==null)heatDetail(heatSelected);
}
function heatDetail(i){heatSelected=i;const c=heatData.cells[i];$('heat-detail').innerHTML='<b>'+heatDays[c.day]+' '+String(c.hour).padStart(2,'0')+':00–'+String(c.hour).padStart(2,'0')+':59 (Київ)</b><div class="keyvalues">'+[['Подій',c.events],['Підтверджених сканувань',c.scans],['Подій із відомим покриттям',c.tracked_events],['Подій / 1000 сканувань',c.rate],['Завершених вимірів',c.completed],['Напрямних результатів',c.directional_n],['Gross %',c.avg_gross],['Net %',c.avg_net],['Win rate %',c.win_pct],['Середній |рух| %',c.avg_move]].map(([k,v])=>'<div><span>'+k+'</span>'+fmt(v)+'</div>').join('')+'</div>'}
$('heat-grid').addEventListener('click',e=>{const b=e.target.closest('[data-heat]');if(b&&heatData)heatDetail(Number(b.dataset.heat))});

function regimeLabel(v){return ({up:'Зростання',down:'Падіння',range:'Флет',unknown:'Невідомо'})[v]||'Невідомо'}
function compRows(rows,labelFn){return table(['Назва','Горизонт, хв','N','Gross','Витрати','Прямий Net','Реверс Net','Win прямий','Win реверс','Оцінка','Реверс оцінка'],rows.map(r=>[esc(labelFn(r.name)),r.horizon,r.n,percent(r.avg_gross),percent(r.avg_cost),percent(r.avg_net),percent(r.reverse_net),percent(r.win_pct),percent(r.reverse_win_pct),fmt(r.rating,1),fmt(r.reverse_rating,1)]))}
async function loadComparison(t){
 const q=new URLSearchParams({days:$(t+'-days').value,horizon:$(t+'-h').value,kind:$(t+'-kind').value,score:String(Math.min(100,Math.max(0,Number($(t+'-score').value)||0)))});
 if($(t+'-regime'))q.set('regime',$(t+'-regime').value);
 const endpoint=t==='ranking'?'coin-ranking':t;
 let d=await api(endpoint+'?'+q);$(t+'-download').href='/api/'+endpoint+'?'+q;
 let min=Math.max(1,Number($(t+'-n').value)||30),rows=t==='regime'?d.results:d;
 if(t==='regime'){
 const r=d.current;
 $('regime-kpis').innerHTML=[['Поточний режим',regimeLabel(r.regime)],['BTC за 60 хв',r.btc_return==null?'—':fmt(r.btc_return)+'%'],['Поріг тренду',fmt(d.threshold)+'%'],['Свічка',time(r.regime_ts)]].map(([k,v])=>'<div class="kpi"><div class="label">'+esc(k)+'</div><strong>'+esc(v)+'</strong></div>').join('');
 $('regime-dist').innerHTML=table(['Режим','Подій','Сильних'],d.distribution.map(r=>[esc(regimeLabel(r.regime)),r.events,r.strong]));
 }
 rows=rows.filter(r=>r.n>=min);
 if(t==='ranking'){let key=$('ranking-side').value==='reverse'?'reverse_rating':'rating';rows.sort((a,b)=>b[key]-a[key]||b.n-a.n)}
 $(t+'-table').innerHTML=compRows(rows,t==='reverse'?n=>types[n]||n:t==='regime'?regimeLabel:n=>n);
}
function drawStrategies(){
 if(!strategyData)return;let p=strategyData.portfolios.filter(x=>!$('strat-group').value||x.group===$('strat-group').value),sel=$('strat-select'),old=sel.value;
 $('strat-note').textContent=(strategyData.enabled?'Симуляції активні':'Нові входи вимкнені')+' · '+strategyData.notional+' $ на позицію · '+'Початкові профілі: '+strategyData.horizon+' хв · оцінка ≥'+strategyData.min_score+' · максимум '+strategyData.max_positions+' позицій на портфель. Віртуальний баланс лише за закритими угодами. Adaptive: N ≥ '+strategyData.adaptive_min_n+', Net ≥ '+strategyData.adaptive_min_net+'%, оцінка ≥ '+strategyData.adaptive_min_rating+'. '+(strategyData.experiments_enabled?'Експерименти активні.':'Експерименти вимкнені.');
 $('strat-kpis').innerHTML=p.map(x=>'<div class="kpi"><div class="label">'+esc(x.name)+'</div><strong>'+fmt(x.balance)+' $</strong><small class="'+(x.pnl<0?'down':'up')+'">'+fmt(x.pnl)+' $ · N '+x.closed+'</small></div>').join('');
 $('strat-table').innerHTML=table(['Стратегія','Старт (Київ)','Горизонт','Правило','Капітал $','Баланс $','Gross $','Витрати $','PnL $','Дохідність','Win rate','Закриті','Відкриті','Прострочені','Missing'],p.map(x=>[esc(x.name),esc(time(x.created)),x.strategy==='adaptive'?'1–240 хв':x.strategy==='adaptive_v2'?'5–60 хв':fmt(x.fixed_horizon??strategyData.horizon,0)+' хв',esc(x.rule),fmt(x.capital),fmt(x.balance),fmt(x.gross),fmt(x.costs),fmt(x.pnl),percent(x.return_pct),percent(x.win_pct),x.closed,x.open,x.overdue,x.missing]));
 sel.innerHTML=p.map(x=>'<option value="'+esc(x.strategy)+'">'+esc(x.name)+'</option>').join('');if(p.some(x=>x.strategy===old))sel.value=old;else if(p.some(x=>x.strategy==='baseline'))sel.value='baseline';
 $('reset-selected').disabled=!strategyData.reset_enabled||!sel.value;$('reset-multi').disabled=!strategyData.reset_enabled;
 drawStrategyDetail()
}
function drawStrategyDetail(){
 const p=strategyData?.portfolios.find(x=>x.strategy===$('strat-select').value);if(!p)return;
 drawEquity(p,'strat-equity');
 $('strat-trades').innerHTML=table(['Час входу','Монета','Тип','Оцінка','Режим','Напрям','Горизонт','Вхід','Вихід','Статус','PnL $','Історичний Net','N','Оцінка','Джерело','Фактичний вихід','Причина','MFE','MAE'],p.trades.map(t=>[esc(time(t.ts)),esc(t.symbol),esc(types[t.kind]),t.score,esc(regimeLabel(t.regime)),t.side===1?'Long':'Short',fmt((t.target-t.ts)/60,0)+' хв',fmt(t.entry,8),fmt(t.exit,8),esc(({open:'Відкрита',closed:'Закрита',missing:'Немає даних'})[t.status]),fmt(t.pnl),percent(t.expected_net),fmt(t.intel_n,0),fmt(t.intel_score,1),esc(({global:'Тип',regime:'Режим',none:'Немає'})[t.evidence_source]||'—'),esc(time(t.exit_ts)),esc(({sl:'SL',tp:'TP',time:'Час'})[t.reason]||'—'),percent(t.mfe),percent(t.mae)]))
}
for(const t of ['reverse','ranking','regime']){
 for(const [k,v] of Object.entries(types))$(t+'-kind').add(new Option(v,k));
 for(const k of ['days','h','kind','regime','score','n'])if($(t+'-'+k))$(t+'-'+k).onchange=load;
}
$('ranking-side').onchange=load;$('strat-select').onchange=drawStrategyDetail;$('strat-group').onchange=drawStrategies;
document.querySelectorAll('[data-fetch]').forEach(b=>b.onclick=load);

const riskLabels={paper:'Основний Paper',baseline:'Базова',reverse:'Реверс',combined:'Комбінована',trend:'За трендом',intelligent:'Intelligence',adaptive:'Adaptive 1.0',impulse_reverse_4h:'Impulse 4H',impulse_reverse_15m:'Impulse 15M',regime_reverse:'Regime Reversal',impulse_30_control:'Impulse 30M Control',impulse_30_exit:'Impulse 30M SL/TP',adaptive_v2:'Adaptive 2.0'};
async function loadRisk(){
 const q=new URLSearchParams({days:$('risk-days').value,fee:String(Math.min(5,Math.max(0,Number($('risk-fee').value)||0)))});
 const d=await api('risk?'+q);$('risk-download').href='/api/risk?'+q;
 const rows=[...d.leaderboard].sort((a,b)=>b.pnl-a.pnl);
 $('risk-leader').innerHTML=table(['Стратегія','Старт (Київ)','N','Net $','Gross $','Витрати $','Net / номінал','Win rate','Просадка $','Просадка %','Беззбиткові витрати','Net $ за сценарієм'],rows.map(r=>[esc(riskLabels[r.strategy]||r.strategy),esc(time(r.created)),r.n,fmt(r.pnl),fmt(r.gross),fmt(r.costs),percent(r.avg_net),percent(r.win_pct),fmt(r.drawdown),percent(r.drawdown_pct),percent(r.break_even_fee),fmt(r.fee_net)]));
 $('risk-paths').innerHTML=table(['Стратегія','N повних / усіх','MFE %','MAE %','SL','TP','Час'],rows.map(r=>[esc(riskLabels[r.strategy]||r.strategy),r.path_n+' / '+r.n,fmt(r.avg_mfe),fmt(r.avg_mae),r.exit_sl,r.exit_tp,r.exit_time]));
 $('risk-coins').innerHTML=table(['Монета','Закриті','PnL $','Найгірша угода $','Макс. MAE %'],d.coins.map(r=>[esc(r.symbol),r.n,fmt(r.pnl),fmt(r.worst),fmt(r.mae_max)]));
 $('risk-forward').innerHTML=table(['День UTC','N','Історичний Net','Фактичний Net'],d.forward.map(r=>[esc(new Date(r.day*1000).toISOString().slice(0,10)),r.n,percent(r.expected),percent(r.actual)]));
 $('risk-resets').innerHTML=table(['Час','Рахунок','Видалено угод'],d.resets.map(r=>[esc(time(r.ts)),esc(riskLabels[r.scope]||r.scope),r.removed]));
}
$('risk-apply').onclick=load;$('risk-days').onchange=load;$('risk-fee').onchange=load;
let resetting=false;
async function resetAccount(scope){
 if(resetting||!scope)return;
 const label=riskLabels[scope]||({all:'ВСІ Paper-портфелі',multi:'всі Multi-Strategy рахунки'})[scope]||scope;
 const confirmation=prompt('Скинути '+label+'? Усі відкриті та закриті угоди цього рахунку будуть видалені без відновлення; ринкові дані залишаться. Зробіть резервну копію бази за потреби. Введіть RESET для підтвердження.');
 if(confirmation!=='RESET')return;
 resetting=true;
 try{
  const r=await fetch('/api/paper/reset',{method:'POST',headers:{'Content-Type':'application/json','X-Ayla-Reset':'1'},body:JSON.stringify({scope,confirm:confirmation})});
  const d=await r.json();if(!r.ok)throw Error(d.detail||r.status);
  alert('Скинуто. Видалено угод: '+d.removed);await load();
 }catch(e){alert('Не вдалося скинути: '+e.message)}finally{resetting=false}
}
$('reset-selected').onclick=()=>resetAccount($('strat-select').value);
$('reset-multi').onclick=()=>resetAccount('multi');
$('reset-paper').onclick=()=>resetAccount('paper');
$('reset-all').onclick=()=>resetAccount('all');
