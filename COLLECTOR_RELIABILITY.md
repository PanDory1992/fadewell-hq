# Odczyt Vinted: harmonogram i obsługa

Stan od 22.12.2026 (porządki „jeden harmonogram”). Wcześniejsze opisy z kolektorem przez Supabase Edge, trybem `degraded` i zewnętrznym strażnikiem Google Apps Script są historią.

## Jedna droga, jeden zegar

- **Jedyna droga do Vinted:** przypięty klient figurophobia/vinted-mcp (curl_cffi) za blokadą sieciową HQ (`cloud/vinted_upstream_gateway.py`). Odczyty publiczne idą anonimowo, odczyty konta przez wspólną sesję zapisaną w Supabase Vault. Starej drogi (cloudscraper, przełącznik `VINTED_TRANSPORT=legacy`, cookie kupującego w sekrecie i zaszyfrowanym pliku) już nie ma.
- **Jedyny zegar:** pg_cron w Supabase. Każde uruchomienie idzie przez Edge `hq-github-scheduler` (zamknięta lista dozwolonych zadań) do GitHub Actions.

| Minuta | Zadanie w bazie | Co uruchamia |
|---|---|---|
| :07 | `dispatch_hq_vinted_primary` | `vinted-cloud-sync.yml`, tryb `scheduled`: odczyt konta (ogłoszenia, stany, wyświetlenia, polubienia), zamówienia, księgowania, portfel |
| :32 | `retry_hq_vinted_primary_if_missed` | ten sam workflow w trybie `retry`, tylko gdy odczyt z :07 nie dotarł (snapshot albo zamówienia starsze niż 40 min); w tym trybie każdy krok sam sprawdza świeżość |
| :37 | `dispatch_hq_storefront` | `storefront-sync.yml` (sklep fadewell.eu, dane publiczne) |
| :47 | `wake_hq_purchase_photos_if_pending` | `purchase-photo-capture.yml`, tylko gdy czeka zlecenie zdjęć zakupu |
| co 2 min | `wake_hq_vinted_worker_if_pending` | wykonawca Vinted Center i relistów, tylko gdy coś czeka dłużej niż minutę |
| co 10 min | `finalize_hq_draft_relists` | przeniesienie DEN po publikacji szkicu z relistu (sama baza) |

**Noc:** między 1:00 a 9:00 czasu warszawskiego zadania z :07, :32, :37 i :47 działają tylko o 1, 4 i 7 (`hq_vinted_primary_due`, liczone w czasie warszawskim, więc działa latem i zimą). Nocne uzgodnienie zamówień z 75 dni idzie o 4:41.

**Ręcznie:** „Pobierz dane z Vinted teraz” w HQ (Edge `hq-vinted-refresh`) uruchamia tryb `manual`.

## Ochrona przed podwójnym zapisem

- `begin_hq_collector_run` daje 12-minutową dzierżawę; drugi wykonawca kończy jako `locked`.
- Jedna sesja konta, jeden zapisujący: wszystkie zadania używające sesji konta są w grupie `vinted-gateway-session`.
- Tylko pełny, zweryfikowany odczyt zapisuje snapshot; częściowy nigdy nie zastępuje ostatniego pełnego.
- Trzy błędy z rzędu otwierają jeden incydent widoczny w HQ; sukces go zamyka.

## Co widać w HQ

„Sprawy i system” pokazuje świeżość kolektora: za dnia do 70 minut „działa”, do 150 „opóźniony”; w nocy odpowiednio 200 i 260 minut. Ścieżka Vinted uchodzi za sprawną przez 4 godziny od udanego odczytu zamówień — dopiero potem Gmail przejmuje jako rezerwa.

## Wycofany strażnik Google Apps Script

Projekt „FADEWELL Vinted Watchdog” na koncie Google (Script ID `14JtVsaK_pfpoVLgSQKaGJ1L6PPH66FaOx6ep_efz0SdaCO0DQ-whZ7t1`) co 5 minut wołał `hq-vinted-watchdog`. Endpoint odpowiada teraz „retired” i niczego nie uruchamia, więc skrypt nie wywołuje już błędów po stronie HQ. Żeby nie przychodziły maile o awariach Google: w projekcie Apps Script otwórz „Wyzwalacze” i usuń wyzwalacz `runWatchdog` (albo usuń cały projekt).

## Kontrola stanu

```sql
select jobname, schedule, active from cron.job order by jobname;

select source, status, started_at, item_count, error
from public.hq_collector_runs
where collector_key = 'vinted_live'
order by started_at desc
limit 30;

select orders_ok_at, public.hq_vinted_primary_healthy() from public.hq_vinted_primary_health where singleton;
```

Źródła przebiegów: `GITHUB_GATEWAY_HOURLY` (:07), `GITHUB_GATEWAY_RETRY` (:32), `GITHUB_MANUAL` (ręcznie). `SUPABASE_EDGE`, `GITHUB_FALLBACK` i `GITHUB_DEGRADED` to historia sprzed 22.12.2026.
