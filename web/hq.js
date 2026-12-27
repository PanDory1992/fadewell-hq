import {createClient} from 'https://esm.sh/@supabase/supabase-js@2';
export {itemTitle,isDenimItem} from './item-title.js?v=20260809-live-title';

export const sb=createClient('https://qgjkxtolyhbwpvncwtkn.supabase.co','sb_publishable_4I4sJO02Tudp00ALX2xbaQ_DHptnBLb');
export const $=id=>document.getElementById(id);
export const dateTime=value=>value?new Intl.DateTimeFormat('pl-PL',{dateStyle:'medium',timeStyle:'short'}).format(new Date(value)): '—';
export const safe=value=>String(value??'').replace(/[&<>"']/g,char=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char]));
export const money=value=>{if(value===null||value===undefined||value==='')return '—';const numeric=Number(value),fraction=Math.abs(numeric%1)>0.000001;return new Intl.NumberFormat('pl-PL',{style:'currency',currency:'PLN',minimumFractionDigits:fraction?2:0,maximumFractionDigits:fraction?2:0}).format(numeric)};
export const date=value=>value?new Intl.DateTimeFormat('pl-PL',{dateStyle:'medium'}).format(new Date(value)): '—';
export const pendingExternalReviews=events=>(events||[]).filter(event=>event.state==='NEEDS_REVIEW');
export const toast=message=>{const el=document.createElement('div');el.className='toast';el.textContent=message;document.body.append(el);setTimeout(()=>el.remove(),2600)};
export const installPreviousTitleProvenance=(container,getItems)=>{const render=()=>{const itemId=container.querySelector('.eyebrow')?.textContent,item=(getItems()||[]).find(row=>row.item_id===itemId),grid=container.querySelector('.detail-grid');if(!item?.live_title||!grid||grid.querySelector('[data-previous-ledger-title]'))return;const previous=String(item.manual_title||item.name||'').trim();if(!previous||previous===String(item.live_title).trim())return;grid.insertAdjacentHTML('beforeend',`<div data-previous-ledger-title><span class="muted small">Tytuł przed Vinted</span><br><b>${safe(previous)}</b></div>`);};new MutationObserver(render).observe(container,{childList:true,subtree:true});render();};
const cacheKey='fadewell-hq-data-v8',cacheMaxAgeMs=2*60*60*1000;
const cacheOpen=()=>new Promise((resolve,reject)=>{const request=indexedDB.open('fadewell-hq',3);request.onupgradeneeded=()=>{const db=request.result;if(db.objectStoreNames.contains('cache'))db.deleteObjectStore('cache');db.createObjectStore('cache')};request.onsuccess=()=>resolve(request.result);request.onerror=()=>reject(request.error)});
const cacheDelete=async()=>{try{const db=await cacheOpen();await new Promise(resolve=>{const request=db.transaction('cache','readwrite').objectStore('cache').clear();request.onsuccess=request.onerror=resolve})}catch{}};
const cacheGet=async()=>{try{const db=await cacheOpen();const cached=await new Promise(resolve=>{const request=db.transaction('cache').objectStore('cache').get(cacheKey);request.onsuccess=()=>resolve(request.result||null);request.onerror=()=>resolve(null)});if(cached?.savedAt&&Date.now()-cached.savedAt>cacheMaxAgeMs){await cacheDelete();return null}return cached}catch{return null}};
const cachePut=async value=>{try{const db=await cacheOpen();await new Promise(resolve=>{const request=db.transaction('cache','readwrite').objectStore('cache').put(value,cacheKey);request.onsuccess=request.onerror=resolve})}catch{}};
const pack=data=>({...data,linked:[...(data.linked||new Map())]});
const unpack=data=>({...data,linked:new Map(data.linked||[])});
const changesSince=async cursor=>{const {data,error}=await sb.rpc('hq_browser_sync_changes_since',{p_after:Number(cursor||0)});if(error)throw error;return data||[]};
const latestCursor=changes=>changes.length?Number(changes[changes.length-1].id):null;
const changedEntities=changes=>new Set((changes||[]).map(change=>String(change.entity||'')));
const loadSnapshotCycles=async()=>{const {data,error}=await sb.rpc('hq_browser_listing_cycles');if(error)throw error;return Array.isArray(data?.snapshots)?data.snapshots:[]};

const pages=[['index.html','Dziś','today'],['operations.html','Sprawy i system','today'],['kpi.html','KPI','money'],['finance.html','Finanse','money'],['storefront.html','Storefront','growth'],['pricing.html','Ceny','money'],['ledger.html','Ledger','stock'],['drafts.html','Szkice','stock'],['wardrobe.html','Live wardrobe','stock'],['triage.html','Triage','stock'],['item-dna.html','Item DNA','stock'],['sourcing.html','Sourcing','stock'],['actions.html','Akcje','actions']];

pages.splice(pages.findIndex(page=>page[0]==='kpi.html'),1);

export async function shell(active){
  if(!document.querySelector('link[href="polish.css"]'))document.head.insertAdjacentHTML('beforeend','<link rel="stylesheet" href="polish.css">');
  $('nav').setAttribute('aria-label','Główna nawigacja HQ');
  $('nav').innerHTML=pages.map(([href,label,group])=>`<a class="nav-${group} ${href===active?'active':''}" ${href===active?'aria-current="page"':''} href="${href}">${label}</a>`).join('')+`<button class="secondary" id="globalSearch" title="Szukaj w Ledgerze · Ctrl+K" aria-label="Szukaj w Ledgerze">⌕</button>`;
  document.addEventListener('keydown',event=>{if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==='k'){event.preventDefault();location.href='ledger.html?focus=search';}});
  $('globalSearch').onclick=()=>location.href='ledger.html?focus=search';
  if(active==='index.html')setTimeout(()=>{const notice=document.querySelector('#kpis .notice'),target=$('openCases');if(notice&&target)target.append(notice)},200);
  if(active==='actions.html')setTimeout(()=>{const wrap=$('itemWrap'),select=$('item');if(!wrap||!select||wrap.querySelector('input[data-item-filter]'))return;const input=document.createElement('input');input.dataset.itemFilter='';input.placeholder='Szukaj DEN lub tytułu…';input.setAttribute('aria-label','Szukaj itemu');wrap.insertBefore(input,select);const options=[...select.options].map(option=>({value:option.value,text:option.text}));input.oninput=()=>{const q=input.value.toLowerCase(),previous=select.value;select.innerHTML=options.filter(option=>!q||option.text.toLowerCase().includes(q)).map(option=>`<option value="${option.value}">${option.text}</option>`).join('');select.value=previous;select.dispatchEvent(new Event('change'))}},200);
  if(active==='ledger.html'){document.addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight'].includes(event.key)||!$('detail')?.open)return;const current=$('detailBody')?.querySelector('.eyebrow')?.textContent,buttons=[...document.querySelectorAll('#rows button[data-item]')],index=buttons.findIndex(button=>button.dataset.item===current);if(index<0)return;event.preventDefault();buttons[(index+(event.key==='ArrowRight'?1:-1)+buttons.length)%buttons.length]?.click()});setTimeout(()=>{const age=new URLSearchParams(location.search).get('age');if(!age)return;const visible=row=>{const days=Number(row.dataset.stockDays);if(age==='bound')return row.dataset.stockDaysUnknown==='true';if(!Number.isFinite(days)||row.dataset.stockDaysUnknown==='true')return false;if(age==='0-30')return days<=30;if(age==='31-60')return days>30&&days<=60;if(age==='61-90')return days>60&&days<=90;if(age==='90+')return days>90;return true};[...document.querySelectorAll('#rows tr')].forEach(row=>row.hidden=!visible(row))},350)}
  $('login').onclick=async()=>{
    const {error}=await sb.auth.signInWithOAuth({provider:'github',options:{scopes:'repo',redirectTo:location.origin+location.pathname}});
    if(error) $('status').textContent=`Logowanie: ${error.message}`;
  };
  $('logout').onclick=async()=>{await sb.auth.signOut(); location.reload();};
  const {data:{session}}=await sb.auth.getSession();
  if(!session){$('status').textContent='Zaloguj się przez GitHub, aby otworzyć prywatny prototyp HQ.';return false;}
  const {data:owner,error}=await sb.rpc('claim_first_hq_owner');
  if(error||!owner){$('status').textContent=error?.message||'To konto nie ma dostępu ownera.';return false;}
  $('login').hidden=true;$('logout').hidden=false;$('status').textContent=session.user.email||'HQ owner';
  hotButton(active).catch(()=>{});
  document.addEventListener('hq:data-refreshed',()=>{const status=$('status');if(status)status.textContent='Dane HQ zaktualizowane';if(active==='index.html'&&!sessionStorage.getItem('hq-home-refreshed')){sessionStorage.setItem('hq-home-refreshed','1');setTimeout(()=>location.reload(),250)}},{once:true});
  return true;
}

// Gorący guzik / Odpalaj maszynę (26.12.2026): one switch for all HQ traffic on the Vinted account.
// Self-check (27.12.2026): after either button HQ checks on its own that everything
// really started (or stopped) and shows the result here; it refreshes while checking.
let hotTimer;
// The check result is shown only in "Sprawy i system" (Miki, 27.12.2026); other pages keep the button.
async function hotButton(page){
  let bar=document.getElementById('hotButton');
  if(!bar){bar=document.createElement('div');bar.id='hotButton';$('nav').after(bar);}
  const {data,error}=await sb.from('hq_vinted_safety').select('paused,reason,changed_at,changed_via,check_state,check_result,check_finished_at').eq('id',true).maybeSingle();
  if(error){bar.hidden=true;return;}
  // An OK result is a snapshot of that moment: shown for 24 hours, then the bar goes back to plain.
  const fresh=data?.check_state!=='OK'||Date.now()-Date.parse(data?.check_finished_at||0)<24*3600*1000;
  const paused=!!data?.paused,state=fresh?(data?.check_state||''):'',checks=Array.isArray(data?.check_result)?data.check_result:[];
  const mark={ok:'✓',wait:'…',fail:'✗'};
  const list=checks.map(c=>`<span class="hot-check hot-${safe(c.state)}">${mark[c.state]||'·'} ${safe(c.label)}: ${safe(c.detail||'')}</span>`).join('');
  const when=data?.check_finished_at?safe(dateTime(data.check_finished_at)):'';
  const verdict=page!=='operations.html'?'':state==='CHECKING'
    ?`<div class="hot-result hot-checking"><b>${paused?'Sprawdzam, czy wszystko stanęło…':'Maszyna rusza — sprawdzam, czy wszystko działa…'}</b>${list}</div>`
    :state==='OK'
      ?`<div class="hot-result hot-ok"><b>${paused?'✅ Wszystko stoi — sprawdzone':'✅ Wszystko działa po staremu — sprawdzone'} ${when}</b>${list}</div>`
      :state==='PROBLEM'
        ?`<div class="hot-result hot-problem"><b>⚠️ ${paused?'Nie wszystko stanęło':'Nie wszystko ruszyło'} — ${when}</b>${list}</div>`
        :'';
  bar.hidden=false;bar.className='hot-bar '+(paused?'hot-paused':'hot-live');
  bar.innerHTML=(paused
    ?`<span><b>Ruch HQ na koncie Vinted wstrzymany</b> <span class="small">od ${safe(dateTime(data.changed_at))}${data.reason?` · ${safe(data.reason)}`:''}</span></span><button id="hotResume" class="hot-go">Odpalaj maszynę</button>`
    :`<span class="small muted">Ruch HQ na koncie Vinted: działa</span><button id="hotPause" class="hot-danger" title="Natychmiast wstrzymuje cały ruch HQ na Twoim koncie Vinted">🔥 Gorący guzik</button>`)+verdict;
  clearTimeout(hotTimer);
  if(state==='CHECKING'&&page==='operations.html')hotTimer=setTimeout(()=>hotButton(page).catch(()=>{}),15000);
  const run=async(pausedNext,reason,button)=>{button.disabled=true;const {error}=await sb.rpc('set_hq_vinted_pause',{p_paused:pausedNext,p_reason:reason||null});if(error){button.disabled=false;alert(error.message);return;}await hotButton(page);};
  if(paused)$('hotResume').onclick=e=>{if(confirm('Odpalić maszynę? HQ wznowi godzinny odczyt konta, wykonawcę relistów, szkiców i czatu, zdjęcia zakupów i nocne uzgadnianie zamówień, od razu raz odczyta konto i samo sprawdzi, czy wszystko ruszyło (wynik w zakładce Sprawy i system). Czekające zlecenia ruszą po kolei.'))run(false,'Wznowione przyciskiem Odpalaj maszynę',e.currentTarget)};
  else $('hotPause').onclick=e=>{const reason=prompt('Gorący guzik: HQ natychmiast przestanie łączyć się z Twoim kontem Vinted (odczyty, relisty, szkice, czat, zamówienia), przerwie trwające przebiegi i sprawdzi, czy wszystko stanęło (wynik w zakładce Sprawy i system). Nic nie zostanie usunięte. Powód (opcjonalnie):','');if(reason!==null)run(true,reason||'Gorący guzik',e.currentTarget)};
}

function buildData({ledgerItems,legacyItems,snapshotCycles,reviews,events,eventsError,relistCandidates,relistCandidatesError,gmailEvents,gmailError,latestGmailBusinessEvents,latestGmailBusinessEventsError,transactionExceptions,transactionExceptionsError,qualityReport,qualityReportError,collectorHealth,collectorHealthError,emailSyncState,emailSyncError,emailSyncRuns,emailSyncRunsError,collectorRuns,collectorRunsError}){
  const source=(ledgerItems||[]).length?'ledger':(legacyItems||[]).length?'legacy':'empty';
  const items=source==='ledger'?(ledgerItems||[]):(legacyItems||[]).map(item=>({
    ...item,
    flip_tier:item.flip_tier||item.tier||null,
    estimate_range:item.estimate_range||null,
    estimate_sale_price:item.estimate_sale_price??null,
    estimate_net_profit:item.estimate_net_profit??null,
    purchased_on:item.purchased_on||null,
    listed_on:item.listed_on||null,
    sold_on:item.sold_on||null,
    live_list_price:item.live_list_price??null
  }));
  const pendingRelists=relistCandidates||[];
  const pendingByItem=new Map(pendingRelists.map(candidate=>[String(candidate.item_id),candidate]));
  const itemsWithPending=items.map(item=>({...item,relist_pending:pendingByItem.get(String(item.item_id))||null}));
  const allSnapshots=snapshotCycles||[];
  const cloudSnapshots=allSnapshots.filter(snapshot=>['github_actions_vinted','supabase_edge_vinted'].includes(String(snapshot.source||'')));
  const cyclePool=cloudSnapshots.length?cloudSnapshots:allSnapshots;
  const cycleTimes=[...new Set(cyclePool.map(snapshot=>snapshot.captured_at).filter(Boolean))].sort().reverse();
  const latestCapturedAt=cycleTimes[0]||'';
  const previousCapturedAt=cycleTimes[1]||'';
  const latestCycle=cyclePool.filter(snapshot=>snapshot.captured_at===latestCapturedAt);
  const previousCycle=cyclePool.filter(snapshot=>snapshot.captured_at===previousCapturedAt);
  const linked=new Map(itemsWithPending.filter(item=>item.vinted_item_id).map(item=>[String(item.vinted_item_id),item]));
  const latestIds=new Set(latestCycle.map(snapshot=>String(snapshot.vinted_item_id)));
  const previousIds=new Set(previousCycle.map(snapshot=>String(snapshot.vinted_item_id)));
  const liveById=new Map(latestCycle.map(snapshot=>[String(snapshot.vinted_item_id),snapshot]));
  const pendingConfirmation=[];
  previousCycle.forEach(snapshot=>{
    const id=String(snapshot.vinted_item_id);
    const item=linked.get(id);
    if(!latestIds.has(id)&&item?.ledger_status!=='SOLD'){
      liveById.set(id,{...snapshot,pending_confirmation:true});
      pendingConfirmation.push(id);
    }
  });
  const live=[...liveById.values()].filter(snapshot=>linked.get(String(snapshot.vinted_item_id))?.ledger_status!=='SOLD');
  const missing=previousCapturedAt?itemsWithPending.filter(item=>item.ledger_status==='LISTED-BACKLOG'&&!item.storefront_hidden&&item.vinted_item_id&&!latestIds.has(String(item.vinted_item_id))&&!previousIds.has(String(item.vinted_item_id))):[];
  const pendingGmailReviews=gmailEvents||[];
  return {ledgerItems:ledgerItems||[],legacyItems:legacyItems||[],cycleSnapshots:allSnapshots,items:itemsWithPending,snapshots:live,relistCandidates:pendingRelists,relistCandidatesError,reviews:reviews||[],events:events||[],eventsError,gmailEvents:pendingGmailReviews,gmailError,latestGmailBusinessEvent:(latestGmailBusinessEvents||[])[0]||null,latestGmailBusinessEventsError,transactionExceptions:transactionExceptions||[],transactionExceptionsError,qualityReport:(qualityReport||[])[0]||null,qualityReportError,collectorHealth:collectorHealth||null,collectorHealthError,emailSyncState:emailSyncState||null,emailSyncError,emailSyncRun:(emailSyncRuns||[])[0]||null,emailSyncRunsError,collectorRun:(collectorRuns||[])[0]||null,collectorRunsError,pendingGmailReviews,source,linked,missing,latestCapturedAt,previousCapturedAt,pendingConfirmation};
}

async function loadData(){
  const status=$('status');if(status)status.textContent='Wczytuję podstawowe dane HQ…';
  const [{data:ledgerItems,error:ledgerError},{data:legacyItems,error:legacyError},snapshotCycles,{data:reviews,error:reviewsError},{data:events,error:eventsError},{data:relistCandidates,error:relistCandidatesError}]=await Promise.all([
    sb.from('hq_ledger_items').select('*').order('item_id'),
    sb.from('hq_items').select('*').order('item_id'),
    loadSnapshotCycles(),
    sb.from('hq_review_queue').select('*').eq('state','OPEN').order('created_at',{ascending:false}),
    sb.from('hq_ledger_events').select('item_id,event_type,occurred_on,amount,detail,source,created_at,external_key').order('created_at',{ascending:false}).limit(30),
    sb.from('hq_vinted_relist_candidates').select('*').eq('state','PENDING').order('updated_at',{ascending:false}).limit(200)
  ]);
  if(reviewsError||relistCandidatesError) throw (reviewsError||relistCandidatesError);
  if(ledgerError&&legacyError) throw ledgerError;
  if(status)status.textContent='Dane podstawowe gotowe · dociągam diagnostykę…';
  const [{data:gmailEvents,error:gmailError},{data:latestGmailBusinessEvents,error:latestGmailBusinessEventsError},{data:transactionExceptions,error:transactionExceptionsError},{data:qualityReport,error:qualityReportError},{data:collectorHealth,error:collectorHealthError},{data:emailSyncState,error:emailSyncError},{data:emailSyncRuns,error:emailSyncRunsError},{data:collectorRuns,error:collectorRunsError}]=await Promise.all([
    sb.from('hq_external_events').select('source_event_id,event_type,state,occurred_at,item_title,amount,vinted_transaction_id,evidence,created_at').eq('source','GMAIL_VINTED').eq('state','NEEDS_REVIEW').order('created_at',{ascending:false}).limit(1000),
    sb.from('hq_external_events').select('source_event_id,event_type,state,occurred_at,item_title,amount,vinted_transaction_id,matched_item_id,ledger_event_id,created_at').eq('source','GMAIL_VINTED').in('state',['AUTO_APPLIED','MANUAL_RESOLVED']).in('event_type',['SALE_PENDING','SALE_CONFIRMED','PURCHASE_CONFIRMED','PURCHASE_BUNDLE']).order('created_at',{ascending:false}).limit(1),
    sb.from('hq_vinted_operations_exceptions').select('*').order('created_at',{ascending:false}).limit(1000),
    sb.from('hq_vinted_daily_quality_reports').select('report_date,report,created_at').order('report_date',{ascending:false}).limit(1),
    sb.from('hq_collector_control').select('*').eq('collector_key','vinted_live').maybeSingle(),
    sb.from('hq_email_sync_state').select('*').eq('provider','gmail').maybeSingle(),
    sb.from('hq_email_sync_runs').select('*').eq('provider','gmail').order('started_at',{ascending:false}).limit(1),
    sb.from('hq_collector_runs').select('started_at,completed_at,detail,source,status').eq('collector_key','vinted_live').order('started_at',{ascending:false}).limit(1)
  ]);
  if(status)status.textContent='Dane HQ gotowe';
  return buildData({ledgerItems,legacyItems,snapshotCycles,reviews,events,eventsError,relistCandidates,relistCandidatesError,gmailEvents,gmailError,latestGmailBusinessEvents,latestGmailBusinessEventsError,transactionExceptions,transactionExceptionsError,qualityReport,qualityReportError,collectorHealth,collectorHealthError,emailSyncState,emailSyncError,emailSyncRuns,emailSyncRunsError,collectorRuns,collectorRunsError});
}

async function refreshSnapshotData(cached){
  const [snapshotCycles,{data:collectorHealth,error:collectorHealthError},{data:collectorRuns,error:collectorRunsError}]=await Promise.all([
    loadSnapshotCycles(),
    sb.from('hq_collector_control').select('*').eq('collector_key','vinted_live').maybeSingle(),
    sb.from('hq_collector_runs').select('started_at,completed_at,detail,source,status').eq('collector_key','vinted_live').order('started_at',{ascending:false}).limit(1)
  ]);
  return buildData({...cached,snapshotCycles,collectorHealth,collectorHealthError,collectorRuns,collectorRunsError});
}

async function refreshChangedData(cached,entities){
  // The delta feed is deliberately grouped by source collection.  A listing
  // collector run therefore replaces only the two current listing cycles;
  // a ledger edit replaces only the small ledger collection, not all HQ data.
  const next={...cached};
  const tasks=[];
  if(entities.has('hq_listing_snapshots'))tasks.push(Promise.all([
    loadSnapshotCycles(),
    sb.from('hq_collector_control').select('*').eq('collector_key','vinted_live').maybeSingle(),
    sb.from('hq_collector_runs').select('started_at,completed_at,detail,source,status').eq('collector_key','vinted_live').order('started_at',{ascending:false}).limit(1)
  ]).then(([snapshotCycles,collectorHealth,collectorRuns])=>Object.assign(next,{snapshotCycles,collectorHealth:collectorHealth.data,collectorHealthError:collectorHealth.error,collectorRuns:collectorRuns.data,collectorRunsError:collectorRuns.error})));
  if(entities.has('hq_ledger_items'))tasks.push(Promise.all([
    sb.from('hq_ledger_items').select('*').order('item_id'),
    sb.from('hq_items').select('*').order('item_id'),
    sb.from('hq_vinted_relist_candidates').select('*').eq('state','PENDING').order('updated_at',{ascending:false}).limit(200)
  ]).then(([ledger,legacy,relistCandidates])=>Object.assign(next,{ledgerItems:ledger.data,legacyItems:legacy.data,relistCandidates:relistCandidates.data,relistCandidatesError:relistCandidates.error})));
  if(entities.has('hq_review_queue'))tasks.push(sb.from('hq_review_queue').select('*').eq('state','OPEN').order('created_at',{ascending:false}).then(result=>Object.assign(next,{reviews:result.data})));
  if(entities.has('hq_ledger_events'))tasks.push(sb.from('hq_ledger_events').select('item_id,event_type,occurred_on,amount,detail,source,created_at,external_key').order('created_at',{ascending:false}).limit(30).then(result=>Object.assign(next,{events:result.data,eventsError:result.error})));
  if(entities.has('hq_external_events'))tasks.push(Promise.all([
    sb.from('hq_external_events').select('source_event_id,event_type,state,occurred_at,item_title,amount,vinted_transaction_id,evidence,created_at').eq('source','GMAIL_VINTED').eq('state','NEEDS_REVIEW').order('created_at',{ascending:false}).limit(1000),
    sb.from('hq_external_events').select('source_event_id,event_type,state,occurred_at,item_title,amount,vinted_transaction_id,matched_item_id,ledger_event_id,created_at').eq('source','GMAIL_VINTED').in('state',['AUTO_APPLIED','MANUAL_RESOLVED']).in('event_type',['SALE_PENDING','SALE_CONFIRMED','PURCHASE_CONFIRMED','PURCHASE_BUNDLE']).order('created_at',{ascending:false}).limit(1),
    sb.from('hq_vinted_operations_exceptions').select('*').order('created_at',{ascending:false}).limit(1000)
  ]).then(([gmailEvents,latestGmailBusinessEvents,transactionExceptions])=>Object.assign(next,{gmailEvents:gmailEvents.data,gmailError:gmailEvents.error,latestGmailBusinessEvents:latestGmailBusinessEvents.data,latestGmailBusinessEventsError:latestGmailBusinessEvents.error,transactionExceptions:transactionExceptions.data,transactionExceptionsError:transactionExceptions.error})));
  await Promise.all(tasks);
  return buildData(next);
}

export async function data({force=false}={}){
  const cached=await cacheGet();
  // A completed owner action is already committed in Supabase.  Do not make
  // its author wait for the asynchronous browser-delta feed before seeing it.
  if(force){
    const changes=await changesSince(cached?.cursor||0).catch(()=>[]),next=await loadData();
    await cachePut({data:pack(next),cursor:latestCursor(changes)||cached?.cursor||0,savedAt:Date.now()});
    return next;
  }
  if(cached?.data){
    const changes=await changesSince(cached.cursor).catch(()=>null);
    if(changes?.length){
      const entities=changedEntities(changes);
      const incremental=['hq_listing_snapshots','hq_ledger_items','hq_review_queue','hq_ledger_events','hq_external_events'];
      const next=[...entities].every(entity=>incremental.includes(entity))?await refreshChangedData(unpack(cached.data),entities):await loadData();
      await cachePut({data:pack(next),cursor:latestCursor(changes)||cached.cursor||0,savedAt:Date.now()});
      return next;
    }
  }
  if(cached?.data){$('status').textContent='Pokazuję ostatni zapisany stan · sprawdzam zmiany…';const changes=await changesSince(cached.cursor).catch(()=>null);if(changes&&changes.length===0){$('status').textContent='Dane HQ są aktualne';return unpack(cached.data);}loadData().then(async next=>{const data=pack(next),freshChanges=await changesSince(cached.cursor).catch(()=>[]);await cachePut({data,cursor:latestCursor(freshChanges)||cached.cursor||0,savedAt:Date.now()});if(JSON.stringify(data)!==JSON.stringify(cached.data))document.dispatchEvent(new Event('hq:data-refreshed'))}).catch(()=>{});return unpack(cached.data);}
  const changes=await changesSince(0).catch(()=>[]),next=await loadData();await cachePut({data:pack(next),cursor:latestCursor(changes)||0,savedAt:Date.now()});return next;
}

export const statusClass=status=>status==='SOLD'?'sold':status==='LISTED-BACKLOG'?'listed':status==='VOIDED'?'voided':'unlisted';
export const statusLabel=status=>status==='LISTED-BACKLOG'?'Wystawione':status==='UNLISTED-BACKLOG'?'Do wystawienia':status==='SOLD'?'Sprzedane':status==='VOIDED'?'Anulowane':status||'—';
export function itemPhoto(item,snapshots,purchasePhotos){const snapshot=snapshots?.find(row=>String(row.vinted_item_id)===String(item.vinted_item_id));const purchase=purchasePhotos?.get(item.item_id)?.urls?.[0];return item.ledger_status==='UNLISTED-BACKLOG'?(purchase||snapshot?.photo_url||item.last_photo_url||''):(snapshot?.photo_url||item.last_photo_url||'');}
