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
    const s = h.session, check = h.last_whoami;
    const expiresAt = s ? new Date(new Date(s.refreshed_at).getTime() + 7 * 864e5) : null;
    const rejected = check && check.state === 'FAILED' && /401|sesj|session|revok/i.test(check.error || '');
    const expired = expiresAt && expiresAt < new Date();
    $('sessionState').textContent = !s ? 'Brak sesji' : (rejected || expired) ? 'Wymaga ponownego logowania' : 'Połączona';
    $('sessionNote').textContent = s ? `Token odświeżony ${dateTime(s.refreshed_at)}; bez użycia ważny do ok. ${dateTime(expiresAt)}.${check ? ` Ostatnia kontrola konta: ${check.state === 'DONE' ? 'OK' : check.state} (${dateTime(check.finished_at)}).` : ''}` : 'Kliknij „Zaloguj ponownie do Vinted”.';
    $('relogin').classList.toggle('secondary', !(rejected || expired || !s));
    const runs = h.collector_runs || [];
    const ok = runs.find(r => r.status === 'SUCCESS');
    $('lastRead').textContent = ok ? dateTime(ok.completed_at || ok.started_at) : '—';
    $('lastReadNote').textContent = ok ? `${ok.item_count} ogłoszeń · ${ok.source}` : 'Brak udanego odczytu w ostatnich przebiegach';
    const list = $('runs'); list.replaceChildren();
    for (const r of runs) {
      const li = el('li');
      li.append(el('time', dateTime(r.started_at)), el('span', `${r.status === 'SUCCESS' ? 'OK' : r.status} · ${r.source}${r.item_count ? ` · ${r.item_count}` : ''}${r.error ? ` · ${String(r.error).slice(0, 90)}` : ''}`));
      list.append(li);
    }
    return h;
  } catch (error) {
    $('sessionState').textContent = 'Nieznany';
    $('sessionNote').textContent = `Nie udało się pobrać stanu: ${error.message}`;
  }
}

const JOURNAL = {SALE_PENDING: 'Nowa sprzedaż (w drodze)', SALE_RELEASED: 'Pieniądze dostępne', SALE_CANCELLED: 'Sprzedaż anulowana',
  PURCHASE_FROM_BALANCE: 'Zakup z salda', PURCHASE_REFUND: 'Zwrot za zakup', WITHDRAWAL: 'Wypłata na konto', UNEXPLAINED: 'Niewyjaśnione → Sprawy'};
const zl = value => `${Number(value || 0).toLocaleString('pl-PL', {minimumFractionDigits: 2, maximumFractionDigits: 2})} zł`;

async function loadWallet() {
  try {
    const monthStart = new Date(); monthStart.setDate(1); monthStart.setHours(0, 0, 0, 0);
    const [{data: snaps, error: e1}, {data: journal, error: e2}, {data: month, error: e3}] = await Promise.all([
      sb.from('hq_vinted_wallet_snapshots').select('captured_at,available,escrow,expected_escrow,open_sale_orders').order('captured_at', {ascending: false}).limit(1),
      sb.from('hq_vinted_wallet_journal').select('window_end,kind,amount,balance,note').order('window_end', {ascending: false}).limit(12),
      sb.from('hq_vinted_wallet_journal').select('kind,amount').eq('kind', 'WITHDRAWAL').gte('window_end', monthStart.toISOString()),
    ]);
    if (e1 || e2 || e3) throw e1 || e2 || e3;
    const w = (snaps || [])[0];
    if (!w) { $('walletState').textContent = '—'; $('walletNote').textContent = 'Brak odczytu portfela.'; return; }
    const ok = Math.abs(Number(w.escrow) - Number(w.expected_escrow)) <= 0.5;
    const withdrawn = (month || []).reduce((sum, row) => sum + Number(row.amount || 0), 0);
    $('walletState').textContent = `${zl(w.available)} dostępne`;
    $('walletNote').textContent = `W drodze ${zl(w.escrow)} · otwarte sprzedaże w HQ ${zl(w.expected_escrow)} (${w.open_sale_orders}) ${ok ? '✓ zgodne' : '✗ różnica'} · wypłaty na konto w tym miesiącu ${zl(-withdrawn)} · odczyt ${dateTime(w.captured_at)}`;
    const list = $('walletJournal'); list.replaceChildren();
    for (const row of journal || []) {
      const li = el('li');
      li.append(el('time', dateTime(row.window_end)), el('span', `${JOURNAL[row.kind] || row.kind} · ${Number(row.amount) > 0 ? '+' : ''}${zl(row.amount)}${row.note ? ` · ${row.note}` : ''}`));
      list.append(li);
    }
    if (!(journal || []).length) list.append(el('li', 'Dziennik zacznie się od pierwszej zmiany salda.'));
  } catch (error) {
    $('walletState').textContent = 'Nieznany';
    $('walletNote').textContent = `Nie udało się pobrać portfela: ${error.message || error}`;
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

async function relogin() {
  if (!confirm('Otworzyć logowanie do Vinted na tym komputerze? Nowa sesja zastąpi obecną sesję Gateway.')) return;
  $('relogin').disabled = true; $('reloginNote').textContent = 'Tworzę jednorazowy bilet…';
  try {
    const before = (await invoke({action: 'health'})).session?.saved_at || '';
    const t = await invoke({action: 'login_ticket'});
    location.href = t.url;
    $('reloginNote').textContent = 'Otwieram okno logowania na tym komputerze. Zaloguj się do Vinted; HQ odbierze sesję samo (bilet ważny 20 min).';
    const started = Date.now();
    clearInterval(timer);
    timer = setInterval(async () => {
      const h = await loadHealth();
      if (h?.session?.saved_at && h.session.saved_at !== before && h.session.by === 'hq-relogin') {
        $('reloginNote').textContent = 'Nowa sesja odebrana. Sprawdzam konto (whoami)…';
        if (h.last_whoami && new Date(h.last_whoami.finished_at) > new Date(h.session.saved_at)) {
          clearInterval(timer); $('relogin').disabled = false;
          $('reloginNote').textContent = h.last_whoami.state === 'DONE' ? 'Gotowe: nowa sesja działa.' : `Sesja zapisana, ale kontrola konta: ${h.last_whoami.state} ${h.last_whoami.error || ''}`;
          loadCalls();
        }
      } else if (Date.now() - started > 20 * 60 * 1000) {
        clearInterval(timer); $('relogin').disabled = false;
        $('reloginNote').textContent = 'Nie odebrano sesji w 20 minut. Spróbuj ponownie.';
      }
    }, 8000);
  } catch (error) {
    $('relogin').disabled = false; $('reloginNote').textContent = `Nie udało się: ${error.message}`;
  }
}

if (await shell('vinted-center.html')) {
  $('app').hidden = false;
  $('relogin').onclick = relogin;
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
  renderList(); loadHealth(); loadWallet(); loadCalls();
}
