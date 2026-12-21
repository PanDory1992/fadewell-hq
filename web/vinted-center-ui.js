'use strict';
const m=globalThis.VG2_MANIFEST, model=globalThis.VG2Model;
const $=id=>document.getElementById(id);
const labels={read:'Odczyt',write:'Modyfikacja',automation:'Automatyzacja',checkout:'Checkout'};
const scopeLabel={local:'Lokalne',public:'Dane publiczne',account:'Dostep konta',disabled:'Wylaczone'};
const healthLabel={auth_required:'401 - wymagana autoryzacja',unknown:'Nieznany',healthy:'Poprawny',access_denied:'403 · blokada',rate_limited:'429 · limit',invalid_response:'Błędna odpowiedź'};
let state=model.initial(),section='Overview',choice=null;
const create=(tag,text,klass)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(klass)n.className=klass;return n;};
function renderState(){
  $('health').textContent=healthLabel[state.health];$('queue').textContent=state.queued;
  $('last').textContent=state.lastSuccess?new Date(state.lastSuccess).toLocaleTimeString('pl-PL'):'—';$('total').textContent=m.capabilities.length;
  $('healthNote').textContent=state.blocked?'Blokada aktywna. Reset dotyczy tylko lokalnej symulacji, nie konta Vinted.':'Brak aktywnej blokady w symulacji.';
  $('log').replaceChildren();if(!state.log.length)$('log').append(create('li','Uruchom scenariusz testowy.','muted'));
  for(const entry of state.log){const li=create('li');li.append(create('time',new Date(entry.at).toLocaleTimeString('pl-PL')),create('span',entry.message));$('log').append(li);}
}
function detail(c){choice=c;$('detailTitle').textContent=c.name;$('detailText').textContent=`${labels[c.kind]} · ${scopeLabel[c.access_scope]} · nieaktywna operacja live`;
  $('signature').textContent=`${c.name}(${c.signature})`;$('signature').hidden=false;
  $('policy').textContent=c.kind==='read'?'Odczyt wymaga sprawdzonej ścieżki dostępu i walidacji odpowiedzi.':c.kind==='checkout'?'Checkout pozostaje wyłączony. Płatność realizuje właściciel w Vinted.':'Wyłącznie podgląd kontraktu; nie wykonuje modyfikacji ani automatyzacji.';
  $('policy').hidden=false;$('preview').hidden=false;$('result').hidden=true;
}
function renderCatalog(){const rows=model.selected(m,section,$('search').value,$('kind').value);$('count').textContent=`${rows.length} funkcji`;$('cards').replaceChildren();
  if(!rows.length)$('cards').append(create('p','Brak pasujących funkcji.','muted'));
  for(const c of rows){const b=create('button',undefined,'cap');b.append(create('h3',c.name),create('small',`${labels[c.kind]} · ${scopeLabel[c.access_scope]} · podgląd`));b.setAttribute('aria-pressed',String(choice?.name===c.name));b.onclick=()=>{detail(c);renderCatalog();};$('cards').append(b);}
}
function switchSection(name){section=name;choice=null;$('overview').hidden=name!=='Overview';$('catalog').hidden=name==='Overview';$('catalogTitle').textContent=name;$('search').value='';$('kind').value='all';$('detailTitle').textContent='Wybierz funkcję';$('detailText').textContent='Zobacz rzeczywistą sygnaturę upstream i stan wdrożenia.';for(const id of ['signature','policy','preview','result'])$(id).hidden=true;
  for(const b of $('nav').children)b.setAttribute('aria-pressed',String(b.dataset.section===name));if(name!=='Overview')renderCatalog();}
for(const name of ['Overview',...Object.keys(model.sections),'API Explorer']){const b=create('button',name);b.dataset.section=name;b.onclick=()=>switchSection(name);$('nav').append(b);}
for(const b of document.querySelectorAll('[data-event]'))b.onclick=()=>{state=model.simulate(state,b.dataset.event,new Date().toISOString());renderState();};
$('search').oninput=renderCatalog;$('kind').onchange=renderCatalog;$('preview').onclick=()=>{if(!choice)return;$('result').textContent=JSON.stringify({capability:choice.name,mode:'SANDBOX_PREVIEW_ONLY',executed:false,external_side_effects:false},null,2);$('result').hidden=false;};
renderState();switchSection('Overview');
