# FADEWELL HQ — Vinted Gateway 2.0

**Decyzja architektoniczna zatwierdzona przez Miki: 21.12.2026.** Migracja systemu, nie kolejna poprawka 403. Wdrożenie etapowe; produkcyjny cutover wyłącznie po spełnieniu bramek. Budżet dodatkowy: 0 PLN bez osobnej zgody.

## 1. Stan rzeczywisty i diagnoza

Źródło kodu HQ: [`PanDory1992/fadewell-hq@1265e68`](https://github.com/PanDory1992/fadewell-hq/tree/1265e68fcc001915d839951f0d35f176ae84b9c5). Stan zweryfikowany 21.12.2026, nie hipotetyczna architektura.

```mermaid
flowchart TD
  A[Supabase cron :07] --> B[Edge hq-vinted-collector]
  B --> C[Vinted web API: wardrobe]
  B -->|degradacja| D[GitHub Actions vinted-cloud-sync]
  E[HQ: odśwież ręcznie] --> F[Edge hq-vinted-refresh]
  F --> D
  D --> G[Python vinted_snapshot_sync / cloudscraper]
  G --> C
  B --> H[Supabase: snapshot, metadane, resolver]
  G --> H
  I[Gmail Apps Script] --> J[Edge hq-gmail-ingest]
  J --> K[DEN + kolejka zdjęć]
  K --> L[GitHub Actions purchase-photo-capture]
  L --> M[Python purchase_photo_capture: osobna sesja]
  M --> N[Vinted: zamówienie, rozmowa, zdjęcia]
  M --> O[Supabase private storage / DEN]
  P[Storefront cron co godzinę, w nocy 1/4/7] --> Q[Python storefront_live_sync: odrębny klient]
  Q --> C
  Q --> R[Projekcja katalogu / fadewell-site]
```

Rzeczywiste ścieżki: `supabase/functions/hq-vinted-collector/index.ts`, `hq-vinted-refresh`, `hq-gmail-ingest`, `hq-sourcing-photo-capture`; `cloud/vinted_snapshot_sync.py`, `cloud/purchase_photo_capture.py`, `cloud/storefront_live_sync.py`; `.github/workflows/vinted-cloud-sync.yml`, `purchase-photo-capture.yml`, `storefront-sync.yml`; `web/wardrobe.html`. Kolektor używa wspólnej blokady kolektora, ale klient i sesje nie są jednolite na poziomie wszystkich konsumentów.

### Incydent

- 21.12 około 13:07 CET: 63 nieudane przebiegi garderoby; ostatni kompletny 20.12 o 22:07 CET. Edge: HTML 403 Cloudflare z identyfikatorem `cf-ray`; fallback GitHub i ręczne odświeżanie również napotkały 403. W badanym 14-dniowym oknie: 495 odpowiedzi 403.
- Storefront odnotował udany przebieg 21.12 około 13:32 CET; to nie dowodzi zdrowia pozostałych integracji.
- Worker zdjęć miał weekendowe 403; dwa udane odnowienia sesji, ostatnie około 06:38 CET 21.12, nie były pełnym testem pobrania nowych zakupów. W chwili audytu wszystkie 12 zadań miało stan CAPTURED; ostatnie 11.12. Brakuje świeżego dowodu działania tej ścieżki end-to-end.
- Wniosek: 403 oznacza odmowę dostępu, nie awarię HQ ani dowód wygaśnięcia tokena. Dokładna wewnętrzna reguła zabezpieczeń Vinted nie jest dostępna. Powielone klienty, niezależne sesje i rozproszone odpytywanie zwiększają koszt diagnozy i niespójność; nie dowodzą same w sobie przyczyny odmowy. Zmiana biblioteki nie gwarantuje usunięcia 403.

## 2. Figurophobia — rzeczywista architektura upstream

Źródło: [`figurophobia/vinted-mcp@8dd9623`](https://github.com/figurophobia/vinted-mcp/tree/8dd96238c67c134cfd0fe96305264089b00b62ed), kod MIT, eksperymentalna integracja nieoficjalna. Biblioteka Python + CLI + MCP stdio; jeden klient `Vinted`, sesja i metody API; serwer MCP serializuje operacje blokadą. Narzędzia zapisu i checkout są domyślnie ukryte. Zastrzeżenie: endpointy badane głównie dla rynku hiszpańskiego; zgodność PL wymaga dowodu. Sam kod upstream jest bezpłatny, nie jest gwarancją dostępu ani SLA.

```mermaid
flowchart LR
  A[CLI] --> C[Python Vinted client]
  B[MCP stdio: 60 narzędzi] --> C
  S[Konfiguracja sesji] --> C
  C --> D[HTTP / modele / walidacja]
  D --> E[Vinted web API]
```

Referencje: [`mcp_server.py`](https://github.com/figurophobia/vinted-mcp/blob/8dd96238c67c134cfd0fe96305264089b00b62ed/vinted_mcp/mcp_server.py), [`LICENSE`](https://github.com/figurophobia/vinted-mcp/blob/8dd96238c67c134cfd0fe96305264089b00b62ed/LICENSE). Nie instalujemy niezrecenzowanego kodu na komputerze Miki; pin SHA, audyt zależności, licencji, testy kontraktu. Zachowujemy informację o prawach autorskich przy dystrybucji kodu MIT.

## 3. Docelowy system HQ

```mermaid
flowchart TD
  A[HQ: Vinted Center / ręcznie] --> B[Owner-auth Edge API]
  C[Harmonogram / Gmail photo jobs] --> D[Supabase kolejka: zadanie + lease + idempotency]
  B --> D
  D --> E[Python Gateway 2: jeden punkt dostępu]
  E --> F[Polityka uprawnień, schema, limit, circuit breaker]
  F --> G[Adapter Figurophobia: przypięta wersja]
  G -->|jedynie autoryzowany dostęp| H[Vinted]
  F --> I[Sandbox: deterministyczne fixture / symulacje]
  E --> J[Zweryfikowane odczyty i status zdrowia]
  J --> K[Snapshot garderoby / projekcja]
  K --> L[HQ garderoba]
  K --> M[Storefront read model]
  J --> N[Zdjęcia zakupów: prywatny storage]
  J --> O[Cache pozostałych domen / Vinted Center]
  N --> P[DEN: kontrolowane, istniejące powiązania]
  K --> P
  Q[Gmail ingest: niezależny] --> P
  Q --> D
```

Gateway jest logicznym jedynym punktem wejścia, nie publicznym serwerem MCP ani dodatkową płatną usługą. Worker korzysta z istniejących GitHub Actions (wykonanie i harmonogram) oraz Supabase (trwała koordynacja, RLS, lease, metryki, sekret po stronie serwera). Jeden adapter i polityka; wiele procesów nie może oznaczać wielu niezależnych limiterów. Nie zastępujemy HQ, Supabase, DEN ani Gmail. Storefront przestaje sam pobierać Vinted i korzysta z kompletnej zweryfikowanej projekcji. W trybie degradacji ostatni poprawny snapshot pozostaje widoczny z czasem i ostrzeżeniem, nie zamienia się w pusty katalog.

### Kontrakt i bezpieczeństwo

- Oddzielne schematy zadania, próby, rezultatu, stanu dostępu i kompletności; request ID, capability, scope, upstream revision, source timestamps, schema version. Żadnych tokenów, treści rozmów ani danych płatniczych w logach.
- Idempotency key + lease z wygasaniem i fencing token; atomowe publikowanie wyłącznie pełnego snapshotu; testy wyścigu, powtórnego dostarczenia oraz timeout po stronie serwera. Wszystkie migracje DB addytywne, service-role tylko na serwerze, właściciel HQ autoryzowany przed enqueue/read.
- 401: wymagane odnowienie uprawnionej sesji; 403: zatrzymanie wspólnych żądań dla dotkniętego zakresu do jawnego potwierdzenia dostępu; 429: respektowanie Retry-After; błędy sieciowe/5xx: ograniczone ponowienia odczytów, jitter dopiero w workerze; po nieznanym wyniku zapisu brak automatycznych retry. Oddzielny stan zdrowia od statusu zadania.
- Weryfikacja rzeczywistego konta, waluty PLN/rynków, kompletności paginacji i typu kolekcji. Brak ogłoszenia nie oznacza sprzedaży. Resolver, wykluczenia REC, immutable DEN i pochodzenie danych pozostają bez zmian. Nie pobieramy prywatnych danych poza uzasadnionym zakresem.
- Dane z Vinted są niezaufane; UI tekstowo escapuje opis/wiadomości, nie wykonuje osadzonych instrukcji. Ochrona SSRF i limit rozmiaru/typu zdjęć, walidacja redirectów; prywatne signed URLs, deduplikacja hash, deterministyczna kolejność max 3 zdjęć dla dotychczasowego DEN.

## 4. Pełny zakres Figurophobia: 60 narzędzi

Katalog nie oznacza 60 aktywnych operacji live. Wszystkie mają zostać ujęte w kontrakcie i testowym API Explorer. Odczyty uruchamiamy wyłącznie po weryfikacji dostępu, a modyfikacje wymagają odrębnych uprawnień, jawnej akcji użytkownika i oceny skutków. Automatyzacje i checkout w tym wdrożeniu mają bezpieczną demonstrację, nie automatyczne działanie na koncie.

| Obszar | Narzędzia | Docelowa dostępność |
|---|---|---|
| Konto, status | `session_status`, `whoami`, `wallet` | odczyt; dane wrażliwe tylko właściciel |
| Marketplace Explorer | `search`, `search_filters`, `suggest`, `list_categories`, `suggest_category`, `find_brand`, `find_city`, `listing_options`, `get_item`, `similar_items`, `get_seller`, `seller_items` | odczyt |
| Garderoba i aktywność | `my_items`, `list_favorites`, `list_item_likers`, `item_stats`, `list_saved_searches` | odczyt |
| Inbox, oferty, alerty | `list_inbox`, `get_conversation`, `get_offer_status`, `unread_count`, `list_notifications`, `get_offer_constraints` | odczyt |
| Zakupy i sprzedaż | `list_purchases`, `list_sales`, `get_transaction` | odczyt |
| Interakcje | `set_favorite`, `toggle_follow`, `send_message`, `send_offer`, `respond_offer`, `counter_offer`, `offer_to_liker`, `mark_conversation_read`, `delete_message`, `delete_conversation` | sandbox; ewentualnie ręczna akcja po odrębnej autoryzacji |
| Listing Studio | `publish_item`, `publish_draft`, `update_draft`, `edit_item`, `pause_item`, `reserve_item`, `delete_item`, `delete_draft` | sandbox; ewentualnie jawna autoryzacja |
| Ustawienia | `save_search`, `update_profile`, `block_user`, `set_holiday_mode`, `set_bundle_discounts` | sandbox; ewentualnie jawna autoryzacja |
| Automations Lab | `message_all_likers`, `listing_from_photos`, `negotiate_offer`, `relist_item` | symulacja, bez masowych automatycznych akcji |
| Checkout | `pickup_points`, `checkout_prepare`, `checkout_pay`, `checkout_status` | sandbox; płatność finalizuje Miki w normalnym Vinted |

Rozliczenie: 29 odczytów, 23 modyfikacje bezpośrednie, 4 automatyzacje, 4 checkout = 60. `pickup_points` pozostaje w strefie checkout, zgodnie z rejestrem upstream. Wzorzec testu per capability: wejście, rezultat, błędy, stan dostępu, brak niepożądanych efektów; dla operacji zapisu dodatkowo podgląd skutku, ponowienie i nieznany wynik.

## 5. Co zobaczy Miki

Nie zmieniamy logiki prowadzenia biznesu. Vinted Center dodaje: Overview; Connection Health (ostatni udany pełny odczyt, stan zakresu, ostatni błąd, kolejka i źródło); Marketplace Explorer; My Listings; Purchases (import zdjęć i powiązania DEN); Sales; Inbox & Offers; Notifications; Listing Studio; Account/Wallet; Automation Lab; API Explorer ze wszystkimi 60 pozycjami i rozróżnieniem LIVE / SANDBOX / BLOCKED / NOT IMPLEMENTED. Dotychczasowe przyciski odświeżania wywołują tę samą kolejkę co automat. Przy 403 użytkownik dostaje sensowny komunikat o dostępie, nie zielony status na podstawie samego uruchomienia joba. Nie musi obsługiwać MCP ani terminala.

## 6. Harmonogram etapów i bramki

| Etap | Praca Codex | Warunek przejścia |
|---|---|---|
| 0. Baseline | plan, inwentaryzacja obecnego kodu/logów, przypięty upstream | wykonany audyt, zatwierdzenie Miki |
| 1. Fundament | izolowana gałąź, rejestr 60, bezpieczna polityka, contract tests, fixture sandbox | wszystkie testy, zero ruchu Vinted i zmian produkcji |
| 2. Adapter i dane | audyt upstream, schemas per capability, adapter, paginacja i normalizacja, kolejka Supabase/RLS, trwały breaker, idempotency, trace | staging, audyt dostępu i bezpieczeństwa, testy kontraktu, awarii i wyścigów |
| 3. Priorytet operacyjny | garderoba, ręczne i auto odświeżanie, zdjęcia zakupów, storefront; integracja Gmail bez zmian semantyki DEN | porównanie snapshotów, zdjęć max 3 i powiązań; brak zmian DEN z niepełnych danych |
| 4. Vinted Center | UI wszystkich domen, testy 60 narzędzi w odpowiednich trybach, bezpieczny API Explorer, observability | testy UI, uprawnienia, brak ukrytych efektów, prawdziwe etykiety trybu |
| 5. Shadow | min. 72 h obserwacji autoryzowanych odczytów, bez podwójnego publikowania; limit łącznego ruchu i prób | zero utraty danych, brak błędnych statusów i duplikatów, poprawne manual/auto, pełne testy zdjęć zakupów, uzgodnienie porównań; brak świeżego zakupu wymaga fixture + realnego uprawnionego testu istniejącego zakupu |
| 6. Cutover | flagi per consumer, pojedynczy writer, najpierw garderoba, potem zdjęcia, potem storefront, monitorowanie | aktualny stan, sprawdzony rollback i zgodność zakresu dostępu |
| 7. Retirement | po stabilizacji wycofanie starych wywołań, aktualizacja AI_README/runbook, alerty, monitoring zależności | żadnych bezpośrednich rozproszonych klientów, odzyskiwanie i procedura zmian wersji |

Nie ma obietnicy daty cutover bez pozytywnego testu dostępu. Przy 403 w shadow zatrzymujemy dany zakres, zachowujemy dane i diagnozujemy. Nie podwajamy ruchu w celu porównania; używamy snapshotów referencyjnych, fixture i kontrolowanych prób. Próg 72 h to decyzja inżynierska, nie gwarancja niezawodności.

## 7. Odpowiedzialności, środki i ryzyka

**Codex:** wszystkie prace techniczne, testy, draft PR, audyt zależności, telemetryka, udokumentowany rollback, weryfikacja środowiska; uporządkowanie istniejących jobów.

| Ryzyko | Reakcja |
|---|---|
| Vinted odmówi 403 niezależnie od biblioteki | circuit breaker, zachowanie danych, ocena oficjalnej/uprawnionej ścieżki, ręczny import w razie potrzeby |
| Różnica rynku PL vs ES albo zmiana endpointów | pin, fixtures, kontrakt i jawny status unsupported |
| Free tier GitHub Actions / Supabase | zmierzyć aktualne limity i zużycie przed cutover; brak nowych płatnych usług |
| Uszkodzenie DEN / błędne oznaczenie sprzedaży | atomowy pełny snapshot, konserwatywny resolver, staging, backup, rollback |
| Duplikaty zdjęć / zadania zawieszone | lease, idempotency, jawna kolejka i deduplikacja |
| Dublowanie płatności, usunięcie listingu, spam | brak live checkout i masowych automatyzacji, testy sandbox; nie ponawiać nieznanego zapisu |
| Ujawnienie sesji, prywatnych zdjęć lub wiadomości | sejf sekretów, owner auth, RLS, minimum danych, redakcja logów |
| Awaria nowego adaptera | przełączenie flag na ostatni dobry model read-only; stary runner tylko gdy dostęp dozwolony; bez destrukcyjnego rollback DB |

## 8. Definicja ukończenia

Nie uznajemy sukcesu na podstawie samego HTTP 200 lub zielonego workflow. Wdrożenie jest skończone po przejściu etapów 1–7, w tym rzeczywistych testach dozwolonego dostępu, potwierdzonych kompletnych snapshotach i zdjęciach, testach 60 funkcji w odpowiednich trybach oraz po tym, jak każdy konsument korzysta z Gateway. Wersja upstream, stany funkcji i procedura odzyskiwania muszą być jawne. Aktualny stan rozpoczęcia: zatwierdzony plan i rozpoczęcie etapu 1; żaden cutover nie nastąpił.

## 9. Dziennik wdrożenia — 21.12.2026 (etap 2, izolowane testy)

- Draft PR #87 pozostaje odłączony od produkcji. Zakończono 39 testów Python (100% zaliczonych). Pełny manifest 60 funkcji zawiera rzeczywiste sygnatury z przypiętego `mcp_server.py`; to inwentarz parametrów, nie jeszcze wykonywalne schematy wejścia.
- `cloud/vinted_queue_contract.py`: trwały referencyjny model SQLite, deduplikacja żądań ręcznych/auto/storefront, jedna dzierżawa na zakres konta, fencing, zatrzymanie po 401/403, wspólny cooldown 429/5xx oraz maks. 3 próby zadania. Nie jest kolejką produkcyjną. Testy restartu, wyścigu dwóch połączeń, błędów i stale lease.
- `cloud/vinted_read_adapter.py`: adapter obwiedni garderoby testowany na syntetycznych odpowiedziach. Upstream `my_items` zwraca listę bez metadanych paginacji, dlatego pełne snapshoty wymagają osobnego kontraktu strony z licznikami. Przerwanie na drugiej stronie z 403 blokuje zadanie zdjęciowe w tym samym zakresie. Brak adaptera sieciowego i publikacji.
- `cloud/vinted_photo_contract.py`: izolowane planowanie zdjęć (maks. 3, deduplikacja, zgodność transakcji, jednoznaczne mapowanie tytułów bundle na DEN bez kolejności, weryfikacja referencji URL). Brak pobierania lub uploadu zdjęć; niejasność kierujemy do review.
 - `cloud/vinted_queue_postgres_draft.sql`, `cloud/vinted_queue_postgres_checks.sql` i `cloud/test_vinted_queue_postgres.mjs`: projekt SQL (nie migracja) wykonany i przetestowany na izolowanym PostgreSQL 17.5 WASM/PGlite 0.3.15 (przypięty lockfile). RLS, role, blokady, cooldown, fencing oraz atomowe zapisanie zweryfikowanego snapshotu w osobnych tabelach staging i zakończenie zadania. Niekompletne dane lub obca tożsamość powodują rollback stagingu, a nie aktualizację HQ. W HQ jest PG 17.6; brak dev branch. Test wieloprocesowy na prawdziwym serwerze oraz integracja Edge i read model nadal wymagane. Nie zamawiamy płatnej gałęzi.
- Audyt upstream: klient łączy własne ponowienia HTTP i odzyskiwanie sesji oraz transport z impersonacją przeglądarki. Uruchamiamy te mechanizmy jako rozwiązania odmowy 403; Zapis, checkout i automatyzacje nadal nieaktywne.
- Następna bramka: testy równoległych klientów PostgreSQL, owner-auth Edge, integracja atomowego stagingu z istniejącą projekcją HQ; następnie rzeczywisty uprawniony transport. Nie zmieniono produkcji, danych HQ, DEN ani konta Vinted.
- Przygotowano `supabase/functions/hq-vinted-gateway-v2`: odłączony endpoint owner-only z domyślną flagą DISABLED, istniejące `is_hq_owner`, redagowany stan kolejki, ręczne enqueue bez dowolnych parametrów konta/capability. Testy handlera w Node zaliczone; wrapper Deno nie został uruchomiony ani wdrożony. Endpoint nie wysyła żądań Vinted ani nie uruchamia starego workflow. Integracja rzeczywista i weryfikacja uprawnień w środowisku testowym pozostają wymagane.

## 10. Dziennik wdrożenia — 21.12.2026 (integracja workerów i podgląd HQ)

- Wardrobe worker `cloud/vinted_wardrobe_worker.py`: wybór wyłącznie zadania garderoby, DB-time permit przed każdą stroną, atomic staging wraz z niewidocznym wynikiem przy nieznanym rezultacie RPC; zero automatycznych prób po odmowie. Rozszerzenie schematu snapshotu o tytuł, ceny, likes, views, zdjęcie, stan widoczności i etykietę condition. Kontrakt projekcji HQ `vinted_hq_projection.py` zgodny z rzeczywistym schematem `hq_listing_snapshots` odczytanym read-only z Supabase. REC/manual exclusions wstrzykiwane z kanonicznego źródła, niepełna widoczność kończy się review; brak wartości nie zastępowany zerem. Nie publikuje do HQ.
- Photo worker `cloud/vinted_photo_worker.py`: wstrzykiwany transport i private store, limit 3 zdjęć/listing, 12 MiB/zdjęcie, 40 MiB/bundle, pełne dekodowanie JPEG/PNG/WebP przez Pillow 13.0.0, SHA-256, deduplikacja, brak redirectów, bramka przed odczytem i zapisami do storage, wszystkie zdjęcia zweryfikowane przed uploadem. Atomowy manifest SQL wraz z końcem zadania; konflikt lub brak DEN w oczekiwanym zbiorze powoduje rollback. W przypadku utraty potwierdzenia storage mogą pozostać osierocone obiekty staging, ale nie powstaje powiązanie DEN. Transport i private bucket wciąż niepodłączone; fixture-only.
- Vinted Center `web/vinted-center.html` oraz 3 moduły JS: dziewięć domen, API Explorer wszystkich 60 funkcji, wyszukiwanie parametrów, lokalna symulacja 200/403/429/partial. Test modelu i DOM (jsdom 27.0.0) zaliczony, zero komend Vinted. Użytkownik pracuje w Firefox, lokalny pojedynczy podgląd `work/vinted-center-preview.html`. Próba headless Firefox 162.0.1: błąd procesu karty SpawnTarget; screenshot nie powstał. Chrome również nie ukończył testu graficznego. Wizualna akceptacja Firefox nadal otwarta.
- Wszystkie 60 sygnatur ma teraz typowany schemat wejścia i walidator `vinted_capability_schema.py`; sprawdzono prawdziwe aliasy Literal z upstream; kontekst checkout serwerowy wyłączony z publicznego wejścia. To walidacja offline, nie operacje live.
- Wynik: 63/63 testy Python, testy modelu/DOM/owner-handler Node, SQL w PGlite 17.5 wraz z atomowym stagingiem garderoby i zdjęć zaliczone. Test wieloklientowy natywnego PostgreSQL 17.6 `test_vinted_queue_native_pg.mjs` przygotowany; initdb/pg_ctl w Windows ograniczone przez sandbox (restricted token code 87/3), nie wykonano współbieżności na natywnym serwerze. SQLite test wieloklientowy pozostaje zaliczony.
- Następne wymagane bramki: brak kodu 403, realny serwer testowy PostgreSQL, private bucket i autoryzacja w staging, integracja workerów z rzeczywistymi jobami oraz bezpieczna publikacja i 72h shadow. Operacje konta i checkout nieaktywne. Plan pozostaje zatwierdzony; PR #87 draft, main / HQ / DEN / Vinted nietknięte, dodatkowy koszt 0 PLN.


## 11. Dziennik wdrożenia – 21.12.2026 (autoryzowany transport i próba live)

- Miki potwierdził zgodę Vinted na programowy odczyt przez web API. Dodano `cloud/vinted_authorized_web.py`
- Dodano `cloud/vinted_gateway_probe.py`: pojedynczy GET pierwszej strony garderoby, walidacja odpowiedzi i zakresu ofert, zredagowany status bez zawartości odpowiedzi/sekretu. HTTP 200 na publicznej garderobie nie dowodzi zalogowania ani kompletnego snapshotu. Testy Python 73/73 zaliczone (w tym 10 nowych testów transportu i diagnostyki).
- W draft branch istniejący `vinted-cloud-sync.yml` otrzymał ręczny tryb `gateway-probe`, wyłącznie na branchu Gateway; stary job snapshot jest tam wyłączony. Probe używa istniejącego sekretu GitHub `VINTED_BUYER_COOKIE`, bez odczytu wartości przez AI i bez kluczy Supabase. Nie zmieniono main. Repo publiczne, standardowy runner ubuntu-latest; bez dodatkowej usługi płatnej.
- Zweryfikowany świeży log produkcyjnego workflow #2543 (21.12.2026, 17:08 CET): trzy błędy HTTP 403 na pierwszej stronie garderoby, a mimo to końcowy status success (continue-on-error i ostrzeżenie). Nie jest to dowód udanej synchronizacji. Nowa diagnostyka nie ukrywa błędu i nie powtarza odmowy.
- Próba live jeszcze NIE uruchomiona. Lokalny `gh` zgłasza nieprawidłowy token, zintegrowane API GitHub nie udostępnia dispatch, w przeglądarce brak sesji GitHub. Następna akcja: właściciel uruchamia jeden `gateway-probe` na branchu `codex/vinted-gateway-v2-foundation-20261221` z istniejącą autoryzowaną konfiguracją; jeśli 401/403, zatrzymać odczyt i ustalić uprawnienie/sesję z Vinted. Nie uruchamiać ponownie starego joba. Dopiero po pozytywnej próbie przejść do pełnego odczytu w staging, weryfikacji prywatnego zakresu zakupów i shadow 72h. Brak wdrożenia na produkcję.

**Wynik próby live (21.12.2026, 17:38 CET):** po zalogowaniu Miki do GitHub, Codex uruchomił workflow [#2544](https://github.com/PanDory1992/fadewell-hq/actions/runs/50848130685) na gałęzi testowej w trybie `gateway-probe`. Job `snapshot` pominięty, `gateway-probe` zakończył się niepowodzeniem z HTTP **401**, `authentication_required`, wszystkie flagi weryfikacji false, exit code 1. Brak ponowienia, brak odczytanej garderoby, brak publikacji do HQ. Wynik potwierdza nieprzyjęte uwierzytelnienie w tej konfiguracji, nie rozstrzyga czy sesja wygasła, czy nie odpowiada zakresowi/formatowi uprawnień. Jeśli nie działa, uruchomić shadow / cutover.

## 12. Dziennik wdrożenia – 21.12.2026 (osobna autoryzacja i zakresy)

- Miki potwierdził, że posiada zgodę na programowy odczyt web API, ale nie otrzymał instrukcji technicznej. Zalogowanie do Firefox nie zapewnia uprawnienia procesowi GitHub Actions. Nie importujemy sesji przeglądarkowej ani nie ponawiamy odmowy.
- `vinted_identity_probe.py`: pojedynczy GET do udokumentowanego w przypiętym upstream `/api/v2/users/current`, walidacja dokładnego identyfikatora konta, bez wypisywania identyfikatora, danych profilu lub sekretu. Niekompletna konfiguracja kończy się lokalnie kodem 2, bez HTTP. Workflow na draft branch zastępuje `gateway-probe` trybem `gateway-identity` z osobnym, administratorowi powierzonym sekretem i jawnie wybraną metodą uprawnień, bez współdzielenia poprzedniej sesji. Konfiguracji nie wypełniono i nie uruchomiono nowej próby live.
- `vinted_access_policy.py`: 60 pozycji z konserwatywnym podziałem na 10 publicznych, 18 wymagających konta, 1 lokalną i 31 wyłączonych (modyfikacje, automatyzacje, checkout). Publiczny zakres nie jest automatycznym fallbackiem po odmowie; globalna odmowa blokuje ruch sieciowy. Właściwe uprawnienia i tożsamość weryfikowane osobno. Integracja polityki z kolejką produkcyjną nadal wymagana.
- Manifest i lokalny prototyp Vinted Center pokazują rodzaj dostępu przy każdej pozycji oraz osobny scenariusz 401; zachowane testy 403/429/partial. Python: 80/80, model i interakcje DOM zaliczone. Zaktualizowano `work/vinted-center-preview.html`. Nie przeprowadzono ponownej wizualnej akceptacji Firefox. Draft PR #87 head 753ddae6d80540c58458dd9af811e0483674a2f8. Main/HQ/DEN nietknięte.


## 13. Dziennik wdrożenia – 21.12.2026 (transport upstream, Claude)

- Rozstrzygnięcie na prośbę Miki: zdanie z sekcji 11 „Jeśli nie działa, uruchomić shadow / cutover” rozumiemy tak, że shadow i cutover następują wyłącznie po działającym transporcie. Przy błędzie diagnozujemy i nie promujemy zmian.
- Usunięto własny transport `urllib` i sondy Codexa (`vinted_authorized_web`, `vinted_public_web`, sondy identity/gateway/cache, intake cookie). Jedynym transportem Vinted jest niezmodyfikowany `figurophobia/vinted-mcp@8dd9623` (`cloud/gateway_v2_test_deps/requirements-upstream.txt`). Nowe pliki: `cloud/vinted_upstream_gateway.py`, `cloud/vinted_upstream_sources.py`, `cloud/vinted_upstream_identity.py`, tryb workflow `gateway-upstream-identity`. Commit `fbcba34`, testy Gateway 102/102, testy upstream zaliczone.
- Logowanie jak w upstream: `vinted login --wizard --domain pl` (lokalnie `RUN_VINTED_GATEWAY_LOGIN.cmd`), sesja `wizard` w sekrecie `VINTED_GATEWAY_SESSION_SEED`. Odświeżone tokeny zapisywane od razu, zaszyfrowane, w cache Actions. Jeden zapisujący sesję (grupa `vinted-gateway-session`). Strażnik sieciowy: tylko GET i odświeżenie tokenu, tylko hosty vinted.pl, budżet prób, zatrzymanie po 403.
- **Wynik live 21.12.2026 ok. 19:14 CET, run 50866733222 na branchu testowym: HTTP 200, tożsamość konta potwierdzona, 1 żądanie, brak odmowy.** Access token ważny ok. 2 h, refresh token ok. 7 dni. Pierwszy dowód działającego dostępu z GitHub Actions od incydentu z 21.12.
- Jeszcze niesprawdzone: odświeżenie tokenu z zapisem rotacji (następna próba po wygaśnięciu access tokenu), pełny odczyt garderoby, zdjęcia zakupów, storefront, dyspozytor 60 funkcji. Cache sesji jest widoczny tylko na tym branchu, więc przy cutoverze na main potrzebne jest jedno ponowne logowanie. Bez użycia refresh token wygasa po ok. 7 dniach, dlatego harmonogram musi odświeżać sesję co najmniej co kilka dni.
- Main, HQ, DEN nietknięte. Koszt 0 PLN.

## 14. Dziennik wdrożenia – 21.12.2026 wieczór (cutover bez shadow, decyzja Miki)

- **Decyzja Miki:** bez 72 h shadow; wdrożenie produkcyjne tego samego dnia. Zamiast shadow: przełącznik powrotu `VINTED_TRANSPORT` (zmienna repo; `legacy` przywraca cloudscraper) i porównanie z HQ przed przełączeniem.
- **Sesja:** wymuszone odświeżenie tokenu przez upstream `Vinted.refresh` działa; rotacja zapisana. Sesja przeniesiona z cache Actions do Supabase `hq_vinted_gateway_session` (zaszyfrowana kluczem z sekretu `VINTED_GATEWAY_SESSION_SEED`, zapis monotoniczny, tylko service role). Wszystkie workflowy korzystające z konta mają wspólną grupę `vinted-gateway-session` (jeden zapisujący).
- **Porównanie przed cutover:** publiczny odczyt garderoby przez upstream (anonimowy klient, 3 żądania, 200) = 86/86 ogłoszeń zgodnych z HQ, zero różnic ID/cen/tytułów. Konto widzi dodatkowo 53 zamknięte (sprzedane) i 2 ukryte (REC). HQ nadal bierze wyłącznie publiczne ogłoszenia, semantyka bez zmian.
- **Cutover (PR #87 → main `0db2daf`, zgoda Miki):** garderoba, storefront i zdjęcia zakupów łączą się z Vinted przez przypięty `figurophobia/vinted-mcp`; logika zapisu do HQ/DEN bez zmian. Cron `hq-vinted-primary-hourly` (:07) wywołuje teraz `hq-github-scheduler` → `vinted-cloud-sync.yml` (tryb `scheduled`, źródło `GITHUB_GATEWAY_HOURLY`) zamiast funkcji Edge, która dostawała 403.
- **Weryfikacja produkcji:** 20:07 CET Edge 403 → 20:08 CET Gateway zapisał 86 ogłoszeń; 20:09 CET przebieg z harmonogramu również 86; storefront 20:17 CET: 105 obserwacji, 86 wierszy HQ odświeżonych; zdjęcia zakupów: sesja, zamówienia i transakcja odczytane na main.
- **Znaleziony stary błąd zdjęć zakupów (niezależny od 403):** Vinted zmienił ID rozmów na UUID, stary adres `/api/v2/conversations/<id>` zwracał 404. Teraz transakcja pochodzi z wiersza zamówienia → `/api/v2/transactions/<id>` (jak w upstream). Dodano zapasowe zdjęcie z wiersza zamówienia, gdy ogłoszenie zniknęło po sprzedaży.
- **Vinted Center (PR #88):** kolejka `hq_vinted_gateway_calls` (RLS tylko właściciel), Edge `hq-vinted-tools` (wdrożona), worker `cloud/vinted_gateway_tools.py` wywołuje oryginalne funkcje `vinted_mcp.mcp_server`. 29 odczytów LIVE; 27 zapisów/automatyzacji i 4 checkout ZABLOKOWANE do osobnej decyzji. Wyniki tylko w HQ, nigdy w logach.
- Ryzyka otwarte: storefront i kolektor dzielą IP GitHub Actions z innymi; przy 403 przełącznik powrotu nie pomoże (stary transport dostawał 403). Refresh token wygasa po ok. 7 dniach bez użycia; harmonogram zdjęć zakupów (co 4 h) utrzymuje sesję przy życiu.

## 15. Dziennik – 21.12.2026 (audyt HQ, pakiet P0)

- **Bezpieczeństwo:** widoki `hq_vinted_transaction_current`, `hq_vinted_transaction_message_current`, `hq_vinted_operations_exceptions` działały z prawami właściciela bazy, bez sprawdzenia właściciela HQ, z prawem odczytu dla roli `anon` (publiczny klucz w kodzie HQ). Przed poprawką rola `anon` widziała 289 transakcji i 404 powiązania z mailami. Teraz `security_invoker` + odebrane prawa `anon`: `anon` dostaje „permission denied”, właściciel widzi 289, inny zalogowany użytkownik 0.
- **Vinted Center:** karta przebiegów kolektora używała nieistniejącej kolumny `finished_at`; poprawione na `completed_at`.
- **Wycofany kolektor Edge** `hq-vinted-collector` (Vinted odpowiadał 403): odpowiada 410 „retired”; usunięty jego duplikat resolvera `_shared/vinted-resolver.ts`; test kontraktu relist sprawdza teraz żywy kolektor `cloud/vinted_snapshot_sync.py` i `cloud/listing_resolver.py`. Wyczyszczony stan bezpiecznika (`edge_degraded_*`).
- Strażnik Apps Script (`hq-vinted-watchdog`) **zostaje**: po wycofaniu Edge nie uruchamia już trybu „degraded”, a jako niezależny drugi zegar odpala zbieranie tylko, gdy dane są starsze niż 70 min.
- Decyzje właściciela (zapisy na koncie, repo publiczne/prywatne, 2 sprzedaże bez DEN): bez zmian, wstrzymane.

## 16. Dziennik – 21.12.2026 (audyt HQ, pakiet P1, PR #92)

- **Retencja dzienników:** codziennie 03:29 UTC `prune_hq_operational_logs()` — strumień zmian przeglądarki 7 dni (cache przeglądarki wygasa po 2 h), szczegóły pg_cron 14 dni, przebiegi Gmail 30 dni. Pierwsze uruchomienie: −897 tys. / −39 tys. / −35 tys. wierszy; baza 310 MB → 194 MB.
- **Koniec ping-ponga zdjęć:** kolektor i storefront dostają to samo zdjęcie w dwóch wariantach (`/t/…/f800/` i `/tc/…`). Ledger porównuje teraz identyfikator zdjęcia Vinted, nie cały adres. Wcześniej ok. 11 zapisów na listing dziennie; sprawdzone: wariant f800 wobec zapisanego tc zmienia 0 wierszy.
- **Odczyt garderoby z konta właściciela (kolektor godzinowy):** prawdziwe wyświetlenia i polubienia. Tylko listingi widoczne dla kupujących (aktywne i zarezerwowane); zamknięte, ukryte, szkice i przetwarzane odpadają, a brak listingu nigdy nie oznacza sprzedaży. Każdy problem z sesją → publiczny odczyt jak dotąd. Wycofanie: zmienna repo `HQ_VG2_ACCOUNT_READ=false`. Job dołącza do grupy jednego pisarza sesji i domyka wywołania Vinted Center po anulowanym przebiegu.
- **Nocne uzgadnianie zamówień (02:41 UTC):** sprzedaże i zakupy z 75 dni (escrow-orders), każda nowa sprzedaż raz rozwiązywana do listingu przez `/api/v2/transactions/<id>` (paczki też). Fakty w `hq_vinted_order_observations`, werdykty w widoku `hq_vinted_order_reconciliation`, rozbieżności w Sprawach (`VINTED_NO_DEN`, `VINTED_LEDGER_NOT_SOLD`, `VINTED_PRICE_DIFF`, `VINTED_PURCHASE_CANCELLED_DEN_ACTIVE`, `VINTED_PURCHASE_NO_DEN`). Ledger nie jest zmieniany automatycznie.
- **Świadomie nie zrobione:** (1) blokowanie tworzenia DEN do czasu potwierdzenia na Vinted — zamówienie kończy się po kilku dniach, a DEN ma powstać w chwili zakupu (kapitał); zamiast tego noc flaguje zakupy anulowane z aktywnym DEN; (2) przeniesienie ręcznych narzędzi `hq-sourcing-photo-capture` i `hq-purchase-photo-archive` na Gateway — użyte 1 i kilkadziesiąt razy, przechodzi do P2; (3) scalenie odczytu kolektora i storefrontu w jeden — po naprawie zdjęć oszczędność ok. 2 żądań na godzinę nie uzasadnia sprzężenia dwóch potoków.

## 17. Zasady właściciela – 22.12.2026 (Ledger jako kanon, SOLD wymaga zamówienia)

- **Wszystko, co było w Ledgerze do końca 21.12.2026, jest kanonem i nie podlega dyskusji.** Zamówienia Vinted sprzed 22.12.2026 00:00 (Warszawa) zostają tylko jako fakty w `hq_vinted_order_reconciliation` (`canon_period = true`) i nigdy nie otwierają sprawy — także 2 sprzedaże bez DEN (Wrangler, Polo).
- **Ledger jest najwyższym kanonem.** Każdy wpis powstał automatycznie za zgodą lub z korektą Miki, ręcznie przez Miki albo z pierwotnego Ledgera w Excelu. Automatyka nie zmienia istniejących wpisów; korekty można tylko proponować i wymagają zgody Miki. Nowe wpisy muszą być spójne z dotychczasowym Ledgerem i zgodne z historią Vinted. Każda rozbieżność trafia do Spraw (jak w starej architekturze).
- **Od 22.12.2026 (północ, Warszawa) każdy SOLD wymaga zamówienia na Vinted**, chyba że Miki oznaczył sprzedaż ręcznie z adnotacją (zdarzenie SALE ze źródłem MANUAL i niepustą notatką). Widok `hq_ledger_sold_backing`: `MANUAL_ANNOTATED`, `BACKED`, `WAITING_FOR_ORDER` (36 h na nocne uzgodnienie), `NO_VINTED_ORDER` → sprawa `SOLD_WITHOUT_VINTED_ORDER`. Starych wpisów kanonu nie sprawdzamy wstecz. Pierwszy SOLD według reguły (DEN-234, 21.12, 23:55 UTC) ma zamówienie na Vinted.
- Pierwszy przebieg po scaleniu PR #92: kolektor czyta garderobę z konta — 85 listingów, wszystkie z wyświetleniami (8006) i polubieniami (648); uzgadnianie: 28 sprzedaży i 11 zakupów z 75 dni, 25 sprzedaży powiązanych z listingami, 2 sprzedaże bez DEN (Wrangler, Polo) należą do okresu kanonu, więc nie trafiają do Spraw; 1 sprzedaż czeka na powiązanie w następnym przebiegu. Pierwsze zamówienie po kanonie (DEN-234, 22.12 00:54 Warszawa) zgadza się z Ledgerem. Sprawy: 0.

## 18. Vinted jako główne źródło transakcji – 22.12.2026 (decyzje Miki)

- **Decyzje właściciela:** sprzedaż księguje się w chwili pojawienia się zamówienia na Vinted (anulowanie → Sprawy); DEN powstaje tylko dla zakupów z kategorii Vinted jeansy/spodnie, reszta → Sprawy; kapitał = cena + ochrona kupującego + wysyłka, w paczce podział proporcjonalny do cen; odczyt co godzinę razem z kolektorem.
- **Co godzinę:** pełny stan wszystkich ogłoszeń z konta (aktywne, zarezerwowane, ukryte, szkic, w weryfikacji, zamknięte, usunięte), zamówienia sprzedaży i zakupów z 14 dni, szczegóły nowych transakcji, saldo portfela. Raz na noc: 75 dni i odświeżenie drzewa kategorii.
- **Księgowanie:** reguły w bazie (`apply_hq_vinted_order_bookings`), tylko zamówienia od 22.12 00:00 (Warszawa). Sprzedaż po dokładnym ID ogłoszenia; zakup jako nowy DEN z rozbiciem ceny, ochrony i wysyłki w notatce; zdjęcia zakupu przez istniejącą kolejkę.
- **Dlaczego ogłoszenie zniknęło:** `hq_vinted_listing_explanations` — sprzedane / ukryte / szkic / w weryfikacji / relist / usunięte / zamknięte bez zamówienia. Usunięte lub zamknięte bez zamówienia przy wystawionym DEN → Sprawy po 3 h.
- **Gmail jako zapas:** dopóki zamówienia z Vinted są czytane (ostatnie 3 h), maile zostają tylko dowodem (`STANDBY`): nic nie księgują i nie tworzą spraw. Przy awarii Vinted maile przejmują jak dawniej; po powrocie Vinted nic nie księguje się podwójnie.
- **Portfel:** saldo dostępne i „w drodze”. „W drodze” musi równać się sumie otwartych zamówień sprzedaży (21.12: 638,84 zł = 4 zamówienia); rozjazd dłuższy niż 26 h → Sprawy. Historia portfela wymaga silnego uwierzytelnienia (2FA) Miki, więc HQ jej nie czyta.
- **Sprawy:** nowe rodzaje spraw z opisem i przyciskiem „Zamknij z notatką” (zamknięcie nie zmienia Ledgera); kafel „Źródło transakcji” pokazuje, czy działa Vinted, czy Gmail przejął.
- **Dane:** Wrangler (8578229244) → DEN-368 (zakup umowny 1 zł 01.01.2026, sprzedaż 82,46 zł 14.12.2026, decyzja Miki), usunięty z listy wyłączeń; Polo (7849353377) → REC-V-7849353377.

## 19. Relisty i zamknięte ogłoszenia według stanu konta – 22.12.2026

- **Relist** = stare ogłoszenie usunięte z konta Vinted (pełny odczyt konta) i nowe aktywne ogłoszenie tego samego DEN. DEN zostaje ten sam, Ledger dostaje zdarzenie „relist potwierdzony stanem konta”, historia ogłoszeń w `hq_vinted_listing_lineage`. Bez czekania na dwa publiczne odczyty.
- Stare ogłoszenie sprzedane (zamówienie na Vinted) → nigdy relist. Stare ogłoszenie wciąż na koncie (ukryte, szkic, w weryfikacji, zamknięte, aktywne) → nie relist; kandydat czeka z dokładnym powodem na Twoją decyzję. Gdy stan konta jest nieznany (odczyt konta niedostępny), działa dawna reguła dwóch odczytów.
- **Zamknięte ogłoszenia:** Vinted podaje „sposób zamknięcia” (21.12: wszystkie 54 zamknięte = „sold”). Zamówienie lub „sold” przy DEN sprzedanym w kanonie → SOLD. „Sold” bez zamówienia na Vinted przy wystawionym DEN → sprawa `LISTING_MARKED_SOLD_NO_ORDER` (ręczna sprzedaż z adnotacją w Akcjach). Inne zamknięcie → `LISTING_CLOSED_WITHOUT_ORDER`.
- Stan na 22.12 po wdrożeniu: 85 wystawionych DEN widocznych, 52 sprzedane wyjaśnione, 75 starych sprzedaży bez ogłoszenia na koncie; Sprawy: 0. Pierwsze przebiegi: 160 ogłoszeń ze stanami, 2831 kategorii (15 jeansy, 13 spodnie), portfel „w drodze” 638,84 zł = 4 otwarte sprzedaże; Gmail w trybie zapasowym.

## 20. Dziennik portfela Vinted – 22.12.2026

- Historia portfela na Vinted wymaga silnego uwierzytelnienia (2FA) Miki, więc HQ jej nie czyta. Zamiast tego co godzinę zapisuje saldo (dostępne i w drodze) i każdą zmianę między dwoma odczytami tłumaczy zamówieniami (`hq_vinted_wallet_journal`):
  nowa sprzedaż (w drodze +), sprzedaż anulowana (w drodze −), pieniądze dostępne po zakończeniu zamówienia (w drodze → dostępne), zakup opłacony z salda (dostępne − o dokładną kwotę zakupu z tej godziny), zwrot za anulowany zakup (dostępne + o dokładną kwotę), wypłata na konto bankowe (dostępne − bez żadnego zakupu w tej godzinie).
- Każda zmiana niejednoznaczna (np. wypłata i zakup w tej samej godzinie, wzrost salda bez sprzedaży) → `UNEXPLAINED` → Sprawy (`WALLET_UNEXPLAINED`), zamykane z notatką. Dziennik to informacja o gotówce: nigdy nie zmienia Ledgera.
- Test na danych próbnych (wycofany, bez śladu w bazie): wszystkie 5 scenariuszy rozpoznane poprawnie. Vinted Center pokazuje saldo, zgodność „w drodze” z otwartymi sprzedażami, wypłaty na konto w bieżącym miesiącu i ostatnie wpisy dziennika.
- Naprawiony błąd Vinted Center: kafle „Ostatni pełny odczyt garderoby” i „Przebiegi kolektora” nie wypełniały się (przedwczesne `return`).

## 21. Zakładka „Sprawy i system” – 22.12.2026

- Vinted Center, System i Sprawy połączone w jedną zakładkę `operations.html` („Sprawy i system”). Stare adresy `system.html` i `vinted-center.html` przekierowują do odpowiednich sekcji.
- **Od razu widoczne:** ostrzeżenie, gdy sesja Vinted wymaga ponownego logowania (z przyciskiem); pasek „Stan na teraz” (kolektor, relisty, kolejka transakcji, resolver, sesja Vinted, portfel, Gmail jako rezerwa, źródło transakcji); kolejka decyzji z grupami spraw rozwiniętymi tylko wtedy, gdy coś w nich czeka.
- **Rozwijane sekcje:** portfel z dziennikiem, sesja i przebiegi kolektora, poczta (rezerwa) z trybem pracy, Vinted Center (60 funkcji; lista budowana dopiero po rozwinięciu), diagnostyka i granice systemu (stan konta Vinted, integralność DEN, celowe wyłączenia), ostatnia aktywność.
- Zaktualizowane nieaktualne treści: opis kolektora (co godzinę z konta, bez wzmianek o wycofanej ścieżce Edge), Gmail opisany jako rezerwa, granice systemu według reguł z 22.12, „Dziś” liczy także rozbieżności z Vinted i ma progi kolektora zgodne z odczytem co godzinę (70/150 min). Naprawione: kafel „Resolver listingów” zawsze świecił na ostrzegawczo.

## 22. Relist z HQ i mniejszy ruch do Vinted – 22.12.2026

- **Relist jednym kliknięciem** (decyzja Miki): jedyny zapis HQ na koncie Vinted. Przycisk „Relist” na karcie wystawionego DEN otwiera `relist.html`: najpierw podgląd (tylko odczyt ogłoszenia), potem potwierdzenie.
  - **Tryb domyślny – szkic:** HQ zapisuje kopię danych i zdjęć w prywatnym schowku, tworzy na Vinted szkic z tymi samymi danymi (z wymiarami) i obecnymi zdjęciami, dopiero potem usuwa stare ogłoszenie. Miki podmienia zdjęcia i publikuje szkic sam. Co 10 minut HQ sprawdza, czy szkic jest aktywny, i wtedy przenosi DEN na nowe ogłoszenie (nowe zdarzenie „Wystawienie” w Ledgerze, historia nietknięta).
  - **Tryb „opublikuj od razu”:** kopia, usunięcie, czekanie na zniknięcie, publikacja (nowe zdjęcia z telefonu albo obecne), przeniesienie DEN.
  - **Limity:** ten sam DEN raz na 30 dni (liczą się też relisty ręczne), 3 relisty dziennie, jeden w toku; tylko aktywne ogłoszenie bez zamówienia.
  - **Bezpieczeństwo:** blokada sieciowa otwiera w danym kroku tylko jeden rodzaj zapisu; zapis wysyłany raz; niepewny wynik → „Wymaga sprawdzenia”, nic nie jest ponawiane na ślepo; „Sprawdź i opublikuj” niczego nie usuwa. Przerwany relist, szkic z ostrzeżeniem lub nieopublikowany po 24 h → Sprawy.
  - Regulamin Vinted (wersja od 8.10.2026, według wersji brytyjskiej) zabrania wielokrotnego i hurtowego usuwania i ponownego wystawiania tego samego przedmiotu oraz narzędzi zewnętrznych bez zgody Vinted; Miki zaakceptował to ryzyko dla pojedynczych relistów z limitami.
- **Mniej zapytań do Vinted:** odczyt konta co godzinę, w nocy (1:00–9:00) tylko o 1, 4 i 7; Storefront co godzinę (o :37) zamiast co 15 minut, w nocy w tych samych godzinach; zdjęcia zakupów o 1, 4, 7, 12, 17 i 22; nocne pełne uzgodnienie zamówień o 4:41. Ścieżka Vinted uchodzi za sprawną przez 4 godziny od udanego odczytu zamówień, więc Gmail nie przejmuje nocą.

## 23. Sterowanie Vinted z czatu Claude – 22.12.2026

- Miki dyktuje w dowolnym czacie z Claude (np. z telefonu w aucie). Claude kolejkuje zlecenia funkcją `queue_hq_vinted_chat_call` w bazie HQ; baza od razu budzi wykonawcę w chmurze (zapasowo co 2 minuty). Komputer Miki nie musi być włączony.
- **Odczyty bez potwierdzania:** wyszukiwanie w katalogu, skrzynka i rozmowy, stan ofert, ogłoszenia, portfel.
- **Cztery zapisy tylko po odczytaniu i „tak” Miki** (słowa potwierdzenia zapisane przy zleceniu): edycja ogłoszenia wystawionego DEN (cena, tytuł, opis, wymiary), odpowiedź w istniejącej rozmowie, przyjęcie/odrzucenie oferty kupującego, kontroferta. Blokada sieciowa otwiera tylko jeden adres zapisu dla tego jednego zlecenia; zapis wysyłany raz, niepewny wynik bez ponawiania. Zlecenia z ekranu HQ dalej tylko czytają. Bez progu marży — cena to decyzja Miki.
- Relisty bez limitów 30 dni i 3 dziennie (decyzja Miki); zostaje jeden relist w toku naraz.

## 24. Porządki: jeden harmonogram, stare ścieżki usunięte – 22.12.2026

- **Powód:** zewnętrzny strażnik (Google Apps Script co 5 minut) nie znał nocnych okien i 22.12 dorzucił odczyty konta o 5:19, 6:34 i 8:19. Dwa mechanizmy planowania, które o sobie nie wiedziały.
- **Jeden zegar – pg_cron:** odczyt konta o :07, ponowny odczyt o :32 tylko gdy ten z :07 nie dotarł, Storefront o :37, zaległe zdjęcia zakupów o :47; w nocy wszystko tylko o 1, 4 i 7. Szczegóły: `COLLECTOR_RELIABILITY.md`.
- **Usunięte:** strażnik zewnętrzny (endpoint odpowiada „retired”; wyzwalacz Apps Script do usunięcia przez Miki), tryby `watchdog` i `degraded`, stara droga cloudscraper z przełącznikiem `VINTED_TRANSPORT=legacy`, przełącznik `HQ_VG2_ACCOUNT_READ`, stare cookie kupującego i zaszyfrowany plik sesji w zdjęciach zakupów, cogodzinne „podtrzymywanie” tej sesji, jednorazowy skrypt tytułów historycznych, narzędzie porównawcze z migracji, nieużywany endpoint testowy `hq-vinted-gateway-v2`, zadanie gałęzi testowej w workflow.
- Kolektor przez Supabase Edge był wyłączony już 21.12 (odpowiada 410).

