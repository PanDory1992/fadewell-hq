// Vinted Center: the 60 figurophobia/vinted-mcp tools, called through Gateway v2.
// Every call goes to the owner-only Edge function hq-vinted-tools, is queued in
// hq_vinted_gateway_calls and executed by the GitHub worker. All Vinted text is
// rendered as text (never HTML): descriptions and messages are untrusted.
import {shell, $, sb, dateTime} from './hq.js?v=20260809-live-title';

const manifest = globalThis.VG2_MANIFEST;
const KIND = {read: 'Odczyt', write: 'Zapis', automation: 'Automatyzacja', checkout: 'Checkout'};
const SHORTCUTS = [
  ['whoami', 'Moje konto', {}], ['my_items', 'Moje ogłoszenia', {}], ['list_purchases', 'Zakupy', {status: 'all'}],
  ['list_sales', 'Sprzedaż', {status: 'all'}], ['list_inbox', 'Wiadomości', {}], ['list_notifications', 'Powiadomienia', {}],
  ['unread_count', 'Nieprzeczytane', {}], ['wallet', 'Portfel', {}],
];
const live = capability => capability.kind === 'read';
let selected = null, timer = null;

const el = (tag, text, cls) => { const node = document.createElement(tag); if (text !== undefined) node.textContent = text; if (cls) node.className = cls; return node; };

async function invoke(body) {
  const {data, error} = await sb.functions.invoke('hq-vinted-tools', {body});
  if (error) throw new Error(data?.error || error.message || 'Błąd wywołania');
  return data;
}

async function loadHealth() {
  try {
    const h = await invoke({action: 'health'});
    const s = h.session;
    $('sessionState').textContent = s ? 'Połączona' : 'Brak sesji';
    $('sessionNote').textContent = s ? `Token odświeżony ${dateTime(s.refreshed_at)}; ważny bez użycia ok. 7 dni (do ${dateTime(new Date(new Date(s.refreshed_at).getTime() + 7 * 864e5))}). Upstream ${String(s.upstream).slice(0, 7)}.` : 'Zaloguj sesję Gateway (RUN_VINTED_GATEWAY_LOGIN.cmd).';
    const runs = h.collector_runs || [];
    const ok = runs.find(r => r.status === 'SUCCESS');
    $('lastRead').textContent = ok ? dateTime(ok.finished_at || ok.started_at) : '—';
    $('lastReadNote').textContent = ok ? `${ok.item_count} ogłoszeń · ${ok.source}` : 'Brak udanego odczytu w ostatnich przebiegach';
    const list = $('runs'); list.replaceChildren();
    for (const r of runs) {
      const li = el('li');
      li.append(el('time', dateTime(r.started_at)), el('span', `${r.status === 'SUCCESS' ? 'OK' : r.status} · ${r.source}${r.item_count ? ` · ${r.item_count}` : ''}${r.error ? ` · ${String(r.error).slice(0, 90)}` : ''}`));
      list.append(li);
    }
  } catch (error) {
    $('sessionState').textContent = 'Nieznany';
    $('sessionNote').textContent = `Nie udało się pobrać stanu: ${error.message}`;
  }
}

async function loadCalls() {
  const {data} = await sb.from('hq_vinted_gateway_calls').select('id,capability,state,mode,error,requested_at,finished_at').order('requested_at', {ascending: false}).limit(15);
  const list = $('calls'); list.replaceChildren();
  for (const c of data || []) {
    const li = el('li'); const b = el('button', `${c.capability} · ${c.state}`, 'link-button');
    b.onclick = () => { pick(manifest.capabilities.find(x => x.name === c.capability)); watch(c.id); };
    li.append(el('time', dateTime(c.requested_at)), b);
    list.append(li);
  }
}

function renderList() {
  const q = $('search').value.toLowerCase().trim(), kind = $('kind').value;
  const rows = manifest.capabilities.filter(c => (kind === 'all' || c.kind === kind) && `${c.name} ${c.signature}`.toLowerCase().includes(q));
  $('count').textContent = `${rows.length} z ${manifest.capabilities.length} funkcji · ${manifest.capabilities.filter(live).length} na żywo`;
  const box = $('cards'); box.replaceChildren();
  for (const c of rows) {
    const b = el('button', undefined, 'cap'); b.setAttribute('aria-pressed', String(selected?.name === c.name));
    b.append(el('b', c.name), el('small', `${KIND[c.kind]} · ${live(c) ? 'LIVE' : 'ZABLOKOWANE'}`));
    b.onclick = () => pick(c);
    box.append(b);
  }
}

function defaults(c) {
  const out = {};
  for (const part of (c.signature || '').split(/,(?![^\[]*\])/)) {
    const m = part.trim().match(/^(\w+)\s*:[^=]*$/);
    if (m) out[m[1]] = '';
  }
  return out;
}

function pick(c, args) {
  if (!c) return;
  selected = c; clearInterval(timer);
  $('detailTitle').textContent = c.name;
  $('detailKind').textContent = `${KIND[c.kind]} · ${live(c) ? 'LIVE przez Gateway' : 'ZABLOKOWANE w HQ'}`;
  $('signature').textContent = `${c.name}(${c.signature || ''})`;
  $('args').value = JSON.stringify(args ?? defaults(c), null, 1);
  $('run').disabled = !live(c);
  $('policy').textContent = live(c) ? 'Odczyt: wykonuje oryginalna funkcja figurophobia/vinted-mcp na sesji Gateway. Wynik ok. 30–60 s.'
    : c.kind === 'checkout' ? 'Checkout: HQ nie kupuje i nie płaci. Zakup kończysz w Vinted.'
    : 'Zapis na koncie Vinted: zablokowany do Twojej osobnej decyzji dla tej funkcji.';
  $('result').textContent = ''; $('state').textContent = '';
  renderList();
}

async function run(capability, args) {
  $('state').textContent = 'Wysyłam…'; $('result').textContent = '';
  try {
    const call = await invoke({capability, arguments: args});
    watch(call.id);
  } catch (error) { $('state').textContent = `Nie wysłano: ${error.message}`; }
}

function watch(id) {
  clearInterval(timer);
  const started = Date.now();
  const tick = async () => {
    const {data} = await sb.from('hq_vinted_gateway_calls').select('*').eq('id', id).maybeSingle();
    if (!data) return;
    const waiting = data.state === 'QUEUED' || data.state === 'RUNNING';
    $('state').textContent = waiting ? `${data.state === 'QUEUED' ? 'W kolejce' : 'Wykonuje się'}… (${Math.round((Date.now() - started) / 1000)} s)`
      : `${data.state}${data.error ? ` · ${data.error}` : ''} · ${dateTime(data.finished_at)}`;
    if (!waiting) {
      clearInterval(timer);
      $('result').textContent = data.result == null ? '' : JSON.stringify(data.result, null, 1);
      loadCalls();
    } else if (Date.now() - started > 5 * 60 * 1000) {
      clearInterval(timer); $('state').textContent += ' · przekroczono 5 min, sprawdź później w historii';
    }
  };
  tick(); timer = setInterval(tick, 4000);
}

if (await shell('vinted-center.html')) {
  $('app').hidden = false;
  const bar = $('shortcuts');
  for (const [name, label, args] of SHORTCUTS) {
    const b = el('button', label, 'secondary');
    b.onclick = () => { pick(manifest.capabilities.find(c => c.name === name), args); run(name, args); };
    bar.append(b);
  }
  $('search').oninput = renderList; $('kind').onchange = renderList;
  $('run').onclick = () => {
    let args;
    try { args = JSON.parse($('args').value || '{}'); } catch { $('state').textContent = 'Parametry muszą być poprawnym JSON-em.'; return; }
    for (const k of Object.keys(args)) if (args[k] === '') delete args[k];
    run(selected.name, args);
  };
  renderList(); loadHealth(); loadCalls();
}
