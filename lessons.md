# Lessons Learned — ZRO Dashboard

## API Limits & Data Sources

- **⚠️ Etherscan `tokentx` z `contractaddress` (bez `address`) limituje do 10K wyników.** Na ETH z 100K+ transferów pobiera tylko ~10% danych. Zawsze używaj Alchemy `getAssetTransfers` jako primary source.
- **Alchemy `maxCount` max = `0x3E8` (1000).** Ustawienie wyższej wartości (np. `0x7D0`) powoduje error i 0 transferów.
- **Alchemy nie obsługuje BSC i Avalanche** — zwraca `403 Forbidden`. Użyj CSV fallback dla tych chainów.
- **Etherscan free tier nie pokrywa Base, BSC, OP, AVAX** — zwraca: `Free API access is not supported for this chain`. Wymaga płatnego planu lub Alchemy/CSV fallback.
- **Etherscan V2 API rate limit: 5 req/s** — wszystkie skrypty mają `time.sleep(0.22-0.25)` między requestami.

## Workflow & CI/CD

- **Timeout: zawsze 2-3× expected runtime.** Pierwszy run z Alchemy na ETH trwał 55 min. Z timeout 30 min → cancelled. Teraz: 180 min.
- **Alchemy pagination na pełnej historii ETH = 3400+ stron.** Bez MAX_PAGES limit, workflow trwa godzinami. Cap: 2000 stron (2M transferów).
- **Workflow cancelled ≠ workflow failed.** Cancelled nie zapisuje żadnego stanu — trzeba uruchomić od nowa.
- **scan_state.json musi być w `git add` w workflow.** Bez tego incremental scan nie działa (brak lastBlock).
- **⚠️ ZAWSZE `git pull --rebase -X theirs`** dla auto-generowanych JSON-ów. Zwykły `--rebase` crashuje na merge conflict w dużych plikach (5M+ linii). `-X theirs` = dane z workflow zawsze wygrywają (są nowsze). Lekcja z Dolomite, kosztowała nas noc danych w ZRO.
- **`continue-on-error: true`** na krokach detect_fresh + generate_flows — jeśli się wywalą, holder data i tak się zapisze.
- **⚠️ NIGDY nie dodawaj state files do .gitignore** (`cb_monitor_state.json` etc.) jeśli GitHub Actions ich potrzebuje między runami. Gitignored = każdy run zaczyna od zera.
- **`actions/cache` key musi być stabilny.** `hashFiles('script.py')` invaliduje cache przy każdej edycji kodu. Używaj stałego klucza (np. `flow-cache-v1`).
- **Nie auto-labeluj bez weryfikacji.** Wallet z Token Unlocks nie jest automatycznie "Fresh" — może to być stary portfel. Labeling powinien przechodzić przez `detect_fresh.py`.
- **Aging labels musi być OSOBNYM passem.** Jeśli aging code jest wewnątrz pętli "candidates" (walletów bez label), to labeled wallety są pomijane → nigdy nie expire.

## Coinbase Prime Detection

- **`cb_funded: true` = wallet zasilony z hubu CB Prime, który zachowuje własny label.** Reguła "nie nadpisuj labeli" ukrywała ~25M ZRO custody (Token Millionaire z 22M received nie był w tabeli CB). Tabela CB Prime pokazuje label=="Coinbase Prime Investor" LUB cb_funded.
- **Hub→nieznany adres to DISTRIBUTION, nie BUY.** Warunek `from_is_hub and not from_is_cb` liczył każdy transfer z hubu jako BUY (26/95 szło do nie-investorów). BUY tylko gdy odbiorca jest śledzony.
- **Odbiorcy hubu spoza top_holders są auto-dodawani** (received ≥50K, balans ≥100K po fetcher tokenbalance, z filtrem roundtrip). Wcześniej byli niewidzialni.
- **0x9008d19f... = CoW Swap (GPv2Settlement)** — investorzy CB Prime dokupują przez CoW; label w KNOWN_CONTRACTS, żeby INFLOW pokazywał źródło.
- **`has_coinbase_roundtrip` zwraca None przy błędzie API** — caller pomija labelowanie w tym runie zamiast ryzykować fałszywy label przy flaky request.

## Fresh Wallet Detection

- **FRESH label ma TTL (60 dni od wallet_created).** Phase 0 w `detect_fresh.py` wygasza FRESH i NEW_INST jako osobny pass. Cache FRESH też respektuje TTL — inaczej cached wynik reaplikowałby label po wygaśnięciu. Czyszczenie 06.2026 usunęło 12 stale labeli, w tym wallet 877-dniowy (zaszłość sprzed multichain-checku).
- **`label_manual` znaczy "ustawione ręcznie" — auto-labele używają `label_source: "auto_fresh"`.** Wcześniej apply_fresh_wallet_label kłamliwie ustawiał label_manual=True, przez co nic nigdy nie wygasało. Tylko `label_source: "manual"` jest wyłączone z agingu.
- **`is_contract()` musi sprawdzać chainy z saldem, nie tylko ETH.** Safe deployowany na Arbitrum/Base ma kod tylko na L2 — check chainid=1 klasyfikował go jako EOA → fałszywy FRESH zamiast MULTISIG.
- **First activity sprawdza też `txlistinternal`, ale tylko gdy wallet wygląda na fresh** (albo brak jakiejkolwiek aktywności). Internal-only funding zaniżał wiek; warunkowy deep-pass oszczędza requesty na walletach i tak starych.
- **Profil CEX skanuje wszystkie 7 chainów** (koszt: ~7 req jednorazowo per nowy kandydat, pomijalne przy limicie 100K/dzień) — recykler przez Base/BSC nie dostanie już czystego profilu "Independent".


- **`detect_fresh.py` skanuje TYLKO wallety które JUŻ SĄ w `zro_data.json`.** Jeśli wallet nie jest w danych, nie zostanie sprawdzony. Dlatego `fetch_holders.py` musi znaleźć nowe wallety NAJPIERW.
- **EOA bez ETH (tylko ZRO):** `detect_fresh.py` ma fallback z `txlist` na `tokentx` — złapie także wallety zasilone wyłącznie tokenami.
- **"Fresh" = pierwsza transakcja <30 dni, nie "kiedy dostał ZRO".** Stary wallet z 2022 który dopiero teraz kupił ZRO NIE jest fresh.
- **Multichain Consistency:** Skrypty takie jak `monitor_whale_transfers.py` MUszą weryfikować wiek portfela przez pobieranie historii ze wszystkich chainów, tak jak robi to główny skan `detect_fresh.py`. Weryfikacja tylko `chainid=1` doprowadzi do fałszywych alarmów, z tytułu starych wielorybów na warstwie L2 przerzucających swoje pierwsze środki na ETH.
- **Nie mieszaj freshness z zachowaniem na CEX.** Wiek walleta odpowiada na pytanie „czy jest nowy”, a profil CEX odpowiada na pytanie „jak się zachowuje”. `CEX -> wallet` nie powinno samo z siebie dyskwalifikować `Fresh Wallet`, a `wallet -> CEX` powinno raczej budować profil ryzyka niż od razu usuwać label.

## Data Integrity

- **`update_data.py` walidacja:** Blokuje zapis gdy:
  - >50% holderów zniknie (prawdopodobny bug w pipeline)
  - Top holder ma 0 balance
  - >20% labelowanych walletów straciło labele
- **`FORCE_SAVE=1`** pomija walidację (emergency override)
- **Flow data była FAKE** (do 2026-03-20) — `random.uniform()` generował losowe wartości. Naprawione: `generate_flows.py` pobiera prawidłowe transfery z Etherscan.
- **Reorg risk przy incremental scan:** Praktycznie zerowe dla naszego use case. Hourly `refresh_balances.py` sprawdza live `tokenbalance` → naprawia błędy balansów w <1h. Niedzielny full rescan resetuje historię.
- **Manual Data Overrides vs Pipelines:**  ❌ Nigdy nie wprowadzaj ręcznych zmian (np. labeli) bezpośrednio `zro_data.json`, jeśli ten plik jest regularnie przepisywany przez GitHub Actions. Pipeline podczas `git pull --rebase -X theirs` nadpisze i zniszczy manualne poprawki. Zamiast tego zaimplementuj systemowe obejścia wewnątrz samych skryptów (np. wymuszanie labeli poprzez słowniki sprawdzające pod koniec procesu pipeline'owego).

## Multi-Chain

- **3-tier fallback per chain:** Alchemy → Etherscan → CSV. Kolejność ma znaczenie — Alchemy first bo ma pełną paginację.
- **CSV fallback to dane statyczne** — nie odświeżają się automatycznie. BSC/AVAX CSV trzeba ręcznie zaktualizować co jakiś czas ze strony Etherscan/BscScan.
- **Chain holder counts w `zro_data.json`** aktualizują się z `chain_stats` z `fetch_holders.py`. Jeśli chain zwrócił 0 transferów → 0 holderów.

## Dashboard

- **GH Pages cache:** Dodaj `?v=timestamp` do URL przy weryfikacji deploymentu.
- **Local testing:** `python3 -m http.server` — `file://` protokół blokuje `fetch()`.
- **Data freshness indicator:** 🟢 (<2h) / 🟡 (>2h) w footer, auto-refresh co 30s.

## General Patterns

- **Wallet Labels are stored in multiple places:** For the UI, update `KNOWN_CEX_LABELS` in `app.js`. For the python scripts, update `KNOWN_CEX_ADDRESSES` in `auto_label.py`. And to permanently attach it to holder data, update `top_holders` in `zro_data.json` with `.label` and `.type`.
- **Pierwszy run po zmianach zawsze odpów ręcznie** (`gh workflow run`) i sprawdź logi. Nie czekaj na cron.
- **Zawsze sprawdź `headSha` workflow** — jeśli pushowałeś fix i odpaliłeś workflow, sprawdź czy workflow użył nowego SHA. Jeśli nie, anuluj i odpal ponownie.
- **Nie ruszaj tego co nie jest konieczne** — minimalna zmiana, minimal impact.
- **⚠️ NIGDY bare `except: pass`** — silent exception swallowing ukrywa prawdziwe błędy. Zawsze loguj exception. W Dolomite to spowodowało brak 170+ pozycji E-Mode.
- **Cache API results agresywnie** — wyniki które się nie zmienią (wallet age, contract creation date) cachuj na dysk. Eliminuje 95%+ API calls. Pattern: `fresh_cache.json` z result + timestamp.
- **⚠️ Fallback data ukrywa real sell-offy** — jeśli API zwraca balance=0, NIE nadpisuj cachem. 0 może oznaczać "sprzedał wszystko" a nie "API failed". Rozróżniaj: network error vs legitimate zero.

## CSS & HTML (from Dolomite)

- **Po usunięciu HTML elementu → grep ALL JS references.** `getElementById('X')` na nieistniejącym elemencie = null crash który cicho łamie downstream.
- **Check `!important` overrides PRZED zmianą CSS.** `getComputedStyle()` w browser console > ufanie inline styles.
- **Po zmianie kolumn tabeli → audyt WSZYSTKICH `nth-child` selektorów.** CSS selektory cicho nadpisują inline styles.
- **Wait 30-60s na GH Pages deploy.** Nie zakładaj że zmiany są live od razu po push.

## Dashboard Consistency & Data Quality (2026-04-16)

- **Po każdej większej aktualizacji dopisz krótki wpis do `lessons.md`.** Minimum: co zmieniono, co się wysypało, co trzeba pamiętać przy następnym runie.
- **Historyczny snapshot NIE może używać `Date.now()` do filtrów typu last 7d / 30d / 90d.** Wszystkie relative ages i okresy muszą być liczone względem `meta.generated`, inaczej UI pokazuje fałszywe wyniki dla starego `zro_data.json`.
- **`top_holders` trzeba normalizować po pipeline.** Deduplikacja po adresie, zachowanie bogatszych metadanych i cleanup zero-balance holderów powinny być osobnym krokiem końcowym, a nie tylko efektem ubocznym pojedynczych skryptów.
- **Nie zakładaj, że `chains.*.supply` zawsze zgadza się z indeksowanymi balance holderów.** Jeśli tracked balances > configured supply na chainie, dashboard ma to pokazać jako ostrzeżenie zamiast udawać precyzyjny supply breakdown.
- **Sekcja `Fresh Wallets` potrzebuje backfillu metadanych po samym detection.** Sam label `FRESH` nie wystarczy — bez `wallet_created` i `last_flow` sortowanie i age labels robią się mylące albo puste.
- **Smoke testy powinny pilnować integralności danych, nie tylko istnienia kluczy.** Minimum: brak duplikatów adresów w `top_holders`, obecność `meta.integrity`, i sprawdzenie, że frontend kotwiczy czas do snapshotu.
- **Jeśli nie jesteśmy pewni poprawnej wartości źródłowej, nie „naprawiaj” danych ręcznie na chybił-trafił.** Lepiej zapisać anomalię w `meta.integrity`, pokazać ją w UI i poprawić generator źródła przy następnym refreshu.

## Fresh Wallet Sticky Labels (2026-04-17)

- **Po każdej większej zmianie dopisuj wnioski do `lessons.md`.** To ma być stały log decyzji pipeline + UI, nie jednorazowa notatka.
- **`Fresh Wallet` musi być sticky label, nie chwilową heurystyką.** Jeśli portfel dostał status `Fresh Wallet`, pipeline ma już zawsze zachować `label = "Fresh Wallet"` i `type = "FRESH"`, zamiast później agingować go albo relabelować do Coinbase Prime.
- **Sticky Fresh trzeba wymusić w kilku miejscach naraz:** `update_data.py` przy merge holderów, `detect_fresh.py` przy cache/aging i Coinbase pass, `monitor_whale_transfers.py` przy auto-dodawaniu nowych portfeli, oraz `sanitize_zro_data.py` przy końcowej normalizacji snapshotu.
- **`label_manual = true` jest naszym lockiem na Fresh Wallet.** Jeśli wallet jest `FRESH`, to podczas merge i cleanupu trzeba zachować też `fresh = true` oraz `label_manual = true`, inaczej kolejny refresh może ten status zgubić.
- **Normalizacja końcowa ma naprawiać także bieżący snapshot, nie tylko przyszłe runy.** Po zmianie logiki zawsze odpal `sanitize_zro_data.py`, żeby istniejące rekordy dostały nowy, spójny stan bez czekania na następny full refresh.
- **Heurystyki `Fresh Wallet` i backfill muszą używać tej samej współdzielonej logiki multi-chain.** Jeśli `detect_fresh.py`, `backfill_fresh.py` i `monitor_whale_transfers.py` mają własne kopie funkcji, bardzo szybko rozjadą się między sobą.
- **Anty-CEX ma sens jako filtr jakości, ale tylko jeśli działa multi-chain.** Ethereum-only check przepuszcza L2-only proxy/deposit wallety i daje fałszywe `Fresh Wallet`.
- **Bug z `NEW_INST` może ukryć nowe instytucjonalne kontrakty.** Jeśli helper zwraca deployera bez timestampu deployu, późniejsza logika nie potrafi już odróżnić „new institutional” od „old institutional”.
- **Samo `>= 2 interakcje z CEX` jest zbyt toporne jako filtr fresh.** Dwa inboundy z giełdy mogą oznaczać zwykłe kupowanie. Lepiej ważyć dużo mocniej `wallet -> CEX` niż `CEX -> wallet`, i rozróżniać „mały testowy ruch” od „realnego depozytu na giełdę”.
- **Lista adresów CEX powinna mieć jeden backend source of truth.** Jeśli `auto_label.py`, `detect_fresh.py`, `monitor_whale_transfers.py` i `monitor_cb_prime.py` trzymają własne kopie mapy, to po kilku zmianach zaczynają filtrować różne rzeczy.
- **Nowy model anty-CEX dla fresh:** `CEX -> wallet` buduje profil `cex_funded` / `cex_accumulator`, pojedyncze lub lekkie `wallet -> CEX` daje tylko `mixed_cex_activity`, a twarde odrzucenie zostaje dopiero dla `cex_recycler` przy ciężkim recyclingu (`>=20` outboundów do CEX na ETH+Arbitrum).
- **Badge w UI powinien pokazywać ludzki profil, nie surowy reason key.** Jeśli frontend pokaże `cex_funded` albo `heavy_cex_recycling`, to szybko robi się nieczytelny; użytkownik powinien widzieć `CEX funded`, `Active CEX user` itp. z prostym tooltipem.
- **Jeśli celem są duże nowe portfele akumulujące ZRO, sama etykieta `Fresh Wallet` to za mało.** Potrzebny jest drugi wymiar sygnału oparty o `current balance + retention ratio + net accumulation`, żeby odróżnić zwykły nowy wallet od realnego akumulatora.
- **Najbardziej użyteczny scoring dla fresh to nie liczba tx, tylko jakość zatrzymania kapitału.** `retention_ratio = current_balance / total_inbound_zro` oraz `net_accumulation = inbound - outbound` lepiej łapią conviction niż same liczniki transferów.
- **Warto mieć trzy poziomy priorytetu dla świeżych portfeli:** `Accumulator watchlist`, `Accumulator`, `Whale accumulator`. Dzięki temu dashboard może pokazywać nie tylko „kto jest nowy”, ale też „kto wygląda na duży, świeży portfel, który realnie buduje pozycję”.
- **Jeśli celem dashboardu jest discovery, domyślne sortowanie `Fresh Wallets` nie powinno być po samym balance.** Lepszy default to `fresh_signal_score`, a dopiero potem tie-break na `net accumulation`, `retention` i `balance`, bo wtedy najwyżej lądują portfele najbardziej warte uwagi, a nie po prostu największe.
- **Po backfillu fresh walletów zawsze odpal `sanitize_zro_data.py`.** Sam `backfill_fresh.py` może naprawić rekordy w `top_holders`, ale frontend bazuje też na `meta.integrity`; bez ponownej normalizacji dashboard może dalej pokazywać stare liczby braków.
- **Tabela `Fresh Wallets` powinna mieć miękki fallback dla `Created`.** Jeśli z jakiegoś powodu `wallet_created` znów zniknie, lepiej pokazać `First seen` albo `Tracked on snapshot` jako estimate niż pustą kolumnę, która wygląda jak awaria.
- **Po dodaniu nowych badge'y do `Fresh Wallets` trzeba pozwolić adresowej komórce się zawijać.** Sztywne `white-space: nowrap` szybko robi chaos przy `FRESH + Signal + Profile + funded_by`, zwłaszcza na mniejszych szerokościach.
- **Sekcja `Fresh Wallets` zasługuje na własny `colgroup`.** Gdy dokładamy kolumnę `Signal`, trzeba od razu poprawić szerokości kolumn, inaczej fixed-layout ściska najważniejsze treści i tabela wygląda na przypadkową.
- **Sam ranking nie wystarczy do discovery; potrzebny jest też szybki filtr.** Dla `Fresh Wallets` najlepiej działa prosty przełącznik `All / Accumulators / Whale only`, spięty z URL state, żeby dało się jednym kliknięciem przejść od szerokiego skanu do portfeli najwyższej jakości.
- **Jeśli chcesz widzieć `Whale accumulator` bez przełączania widoku, dodaj osobny stat nad tabelą.** To powinien być licznik z całego fresh universe, a nie tylko z aktualnie przefiltrowanej listy, bo inaczej przestaje pełnić rolę szybkiego discovery cue.
- **Dobry discovery stat powinien umieć zrobić drill-down jednym kliknięciem.** Jeśli licznik `Whale Accumulators` jest widoczny nad tabelą, warto dać mu `click-through` do filtra `Whale only`, razem z `aria-pressed`, focus ringiem i aktywnym stanem, żeby działał jak prawdziwa kontrolka, a nie martwa metryka.
- **Premium dashboard nie potrzebuje większej liczby widgetów, tylko lepszego shellu i spokojniejszej hierarchii.** Największy skok jakości daje zwykle: mocniejszy header z utility KPI, bardziej szlachetne surface’y kart oraz tabele z wyraźnym sticky headerem, równym spacingiem i subtelnym hoverem zamiast dokładania kolejnych boxów.
- **Jeśli tabela ma wyglądać premium, musi mieć własny charakter sekcyjny.** Sam globalny hover nie wystarczy; najlepiej działają delikatne akcenty per tabela lub per row type, np. inne left-rail highlighty dla `Fresh`, `Coinbase`, `Accumulators`, `Sellers` i `Whale Transfers`, plus scroll-edge fades i spokojniejsza paginacja.
- **Premium mobile tables nie powinny kończyć się na poziomym scrollu.** Dla najważniejszych discovery tabel lepiej działa tryb `card rows` z `data-label`, gdzie każdy wiersz zamienia się na małą kartę z nazwami pól, a desktop zachowuje klasyczną tabelę.
- **Po dopracowaniu UX tabel warto zrobić realny browser pass, nie tylko smoke test.** Screenshoty mobile szybko wyłapują rzeczy, których testy logiczne nie zobaczą, np. nachodzące na siebie KPI, zbyt ciasne filtry albo puste miejsca w gridzie statów.
- **`ZRO Hodlers` na mobile potrzebuje innego modelu czytania niż desktop.** Przy dużej liczbie chain columns lepiej pokazywać tylko niezerowe balance jako pola karty, zamiast próbować zmieścić pełną desktopową tabelę na wąskim ekranie.
- **Drawer sprawdza się jako drugi poziom gęstości informacji.** Jeśli wiersz ma być szybki do skanowania, ale nadal potrzebujemy więcej kontekstu dla touch UX, lepiej otworzyć lekki detail drawer niż dokładać kolejne badge’e i mikroteksty do samej tabeli.
- **Tokenomics tabele też trzeba traktować jak first-class mobile UI.** Nawet jeśli desktopowo wyglądają dobrze, gęste tabele typu `Funding Rounds` bardzo szybko zaczynają się nakładać na mobile; najlepszym fixem jest ten sam card-row pattern z `data-label`, zamiast ściskania kolumn do granic czytelności.
- **Premium polish najlepiej działa tam, gdzie uspokajamy powierzchnie zamiast dokładania ozdobników.** W `Tokenomics` mocniejszy efekt dały spokojniejsze gradienty, czystsza typografia i lepszy rytm kart niż dokładanie nowych ramek czy dodatkowych wskaźników.
- **Premium motion w drawerze powinien być prawie niewidoczny.** Subtelne `opacity + scale + rise` daje wrażenie jakości i lekkości; cięższe animacje szybko robią się męczące przy częstym otwieraniu szczegółów z tabel.
- **`Flows` muszą rozróżniać net recipient od prawdziwego accumulatora.** Sam dodatni `net_flow` nie wystarczy, bo wtedy cold wallet giełdy albo routingowy adres protokołu zaczynają wyglądać jak akumulatorzy. Dla sensownego rankingu trzeba odfiltrować infrastrukturę, cache-only rows i sprawdzać choć minimalny retention / balance ratio.
- **Chain filter w flowach musi opierać się na chain context transferu, nie na dzisiejszym balance holdera.** Jeśli przy transferze nie zapisujemy `chain`, UI zaczyna filtrować po obecnym rozkładzie balansów, a nie po miejscu, gdzie flow faktycznie zaszedł.
- **Jeśli chain transferu nie da się ustalić pewnie, flow row powinien być oznaczony jako `chain_unresolved`, a nie zgadywany po bieżących balansach.** Dla widoku `All Chains` taki rekord może zostać, ale przy filtrowaniu po sieci lepiej go wyciąć niż pokazać pod potencjalnie złą siecią.
- **`Accumulator` nie powinien opierać się tylko na obecnym balance.** Sam dodatni `net_flow` plus duży historyczny balance potrafi fałszywie wyglądać jak akumulacja; lepszy filtr to połączenie `retention`, `net_flow / total_in` i minimalnego `net_flow / balance`.
- **`Seller` potrzebuje własnego progu jakości, inaczej outflow łapie mikro-szum.** Jeśli wystarczy samo `net_flow < 0`, w tabeli lądują ruchy typu `-1`, `-22` czy `-100 ZRO`, które zaśmiecają discovery i nie są realnym sygnałem dystrybucji.
- **Flow discovery staje się dużo bardziej użyteczny, gdy oprócz kierunku pokażemy też cohort i profil outflow.** Sam `accumulator/seller` to za mało; rozdzielenie na `Organic / Strategic / Coinbase` oraz seller profile typu `CEX outflow`, `Strategic rotation`, `Mixed outflow` czy `Holder redistribution` daje dużo lepszy wgląd w naturę ruchu.
- **`flow_score` powinien porządkować discovery lepiej niż surowy `net_flow`.** Dla accumulatorów warto ważyć `retention`, `net_flow / total_in` i `net_flow / balance`, a dla sellerów dodatkowo wzmacniać prawdopodobny sell pressure do CEX.
- **Jeśli część flow rows ma `chain_unresolved`, trzeba to pokazać w UI.** Uczciwy badge/note typu `N unresolved rows hidden from chain filter` jest lepszy niż ciche znikanie wyników albo zgadywanie sieci po bieżących balansach.
- **Flow toolbar potrzebuje osobnego filtra cohort, nie tylko chain + search.** W praktyce `All / Organic / Strategic / Coinbase` daje dużo większą wartość analityczną niż sama zmiana sortowania, bo użytkownik może od razu przełączyć narrację sekcji bez ręcznego filtrowania wzrokiem.
- **Nowy rebuild `flow_cache.json` najlepiej robić już na aktualnym daily snapshotcie z `origin/master`, nie na starszym lokalnym pliku.** Wtedy flow cache i holder universe są zsynchronizowane, a incremental run może od razu doskanować tylko nowe bloki plus nowe wejścia do top holderów.
- **Incremental rebuild cache potrafi domknąć także nowe wallety, nie tylko nowe bloki.** Jeśli wallet pojawia się w top holder universe, generator robi mu pełny backfill historyczny nawet w trybie przyrostowym, więc jakość discovery poprawia się bez kolejnego pełnego rocznego skanu.
- **Free Etherscan nadal ogranicza pełny multi-chain rebuild, ale dla flow quality najwięcej daje świeży ETH/ARB cache.** To właśnie tam pojawia się główny sygnał, a mniej istotne chainy można traktować jako best-effort dopóki nie przejdziemy na wyższy plan API.
- **`Accumulator` bez źródła inflow to tylko połowa historii.** Dużo lepiej działa rozbicie na `Coinbase funded`, `CEX funded`, `Holder-built`, `Strategic inflow`, `External inflow` i `Mixed inflow`, bo od razu widać skąd faktycznie budowana była pozycja.
- **`Fresh + Flow` warto scalać bezpośrednio w flow rows, a nie tylko w osobnej tabeli `Fresh Wallets`.** Badge typu `Fresh whale`, `Fresh accumulator` albo `Fresh seller` daje od razu discovery signal w kontekście realnego net flow i pomaga szybciej wyłapać nowe duże portfele.
- **`Seller` i `sell pressure` to nie to samo.** Sam ujemny `net_flow` powinien dalej klasyfikować sellera, ale do rankingu i discovery lepszy jest osobny `sell_pressure_score`, który mocniej waży outflow do CEX/Coinbase oraz udział outflow względem aktualnego balance.
- **Ręcznie wpisane `chains.supply` szybko się starzeje i potem psuje wiarygodność dashboardu.** Jeśli holder snapshot jest źródłem prawdy dla warstwy distribution, to `chains.supply` trzeba synchronizować z bieżącym indexed holder universe przy każdym merge, zamiast zostawiać stare “verified” liczby z innego dnia.
- **Najbezpieczniejszy model to rozdzielić kanoniczne `total_supply` od snapshotowego `per-chain supply`.** Globalne procenty w UI mogą dalej liczyć się od `1B`, ale per-chain supply dla distribution powinno pochodzić z aktualnego indexed snapshotu i mieć własny `supply_source` / `supply_synced_at`.
- **`Whale Transfers` też potrzebują sanitizacji historii, nie tylko świeżego skanu.** Samo pomijanie `CEX→CEX` w monitorze nie wystarczy, jeśli stare snapshoty już zawierają takie rekordy; sanitizer powinien je czyścić i deduplikować przed renderem.
- **Znane adresy CEX muszą mieć bezwzględny priorytet w labelowaniu UI.** Jeśli mapa z `top_holders` może nadpisać Coinbase/Binance/OKX etykietą `Whale` albo `Fresh Wallet`, sekcja whale szybko staje się myląca mimo poprawnych surowych danych.
- **`Whale Transfers` najlepiej działa jako feed z lekkim discovery layer, nie jako goła lista txów.** Filtr `All / Buys / Sells / Moves`, kontekstowy badge odbiorcy i prosty `whale score` dają dużo lepszą czytelność bez zmiany samego modelu danych.
- **Przy gęstych tabelach produktowych najwięcej daje summary rail i lepsze “row meaning”, nie dokładanie kolejnych kolumn.** Jeśli nad tabelą masz krótki strip z najważniejszym bilansem, a w wierszu widać `signal`, `context` i `intensity`, to sekcja zaczyna działać jak narzędzie, a nie dump danych.
- **Breakpoint dla rozbudowanych tabel discovery musi wejść wcześniej niż przy prostych tabelach.** Gdy `Flows` i `Whale Transfers` dostają badge’e, meta copy i dodatkowe linie kontekstu, zbyt późne przejście do układu jednokolumnowego kończy się ściskaniem tabeli; lepiej wcześniej złożyć `flow-grid` do jednego słupka i wymusić kontrolowany overflow niż pozwolić layoutowi się rozjechać.
- **W `Flows` lepiej działa układ 3-kolumnowy niż klasyczna tabela `Address / Net Flow / Balance`.** Jeśli balance przeniesiemy do komórki walleta, a prawa kolumna zostanie zarezerwowana tylko dla sygnału i kontekstu, sekcja zaczyna wyglądać jak czytelny compare board zamiast pół-surowego arkusza danych.
- **Jeśli tabela discovery zaczyna wymagać poziomego scrolla, zwykle problemem jest ilość treści w komórce, nie sam grid.** W `Flows` najlepiej zadziałało wycięcie drugorzędnych badge’y i metryk z wiersza oraz zostawienie tylko: kto to jest, ile trzyma i jaki ma sygnał. Reszta może żyć w drawerze szczegółów.
- **W `Flows` użytkownik najczęściej skanuje tylko trzy rzeczy: kto, ile i w którą stronę.** Kwoty USD, `Conviction/Pressure` jako tekst i długie opisy typu `External outflow` lepiej trzymać poza głównym wierszem. Jeśli te dane nie pomagają podjąć decyzji w 1-2 sekundy, powinny wypaść z tabeli i zostać tylko w drawerze albo tooltipie.
- **`Whale Transfers` czyta się najlepiej, gdy generyczne etykiety nie konkurują z prawdziwym sygnałem.** `Organic`, `Track/Watch` i placeholdery typu `Whale` jako główny label robią więcej szumu niż pożytku; lepiej pokazać konkretny byt lub adres, jeden mocny badge jakości (`Prime` / `High`) i ewentualnie balance odbiorcy.
- **Toolbar `Flows` powinien siedzieć tuż nad tabelami, a nie wysoko nad sekcją.** Search, cohort, chain, scope toggle i period pills działają najlepiej jako jedna kompaktowa listwa bezpośrednio nad `Top Accumulators / Top Sellers`; wtedy użytkownik widzi od razu, że steruje właśnie tym porównaniem, a nie całym blokiem statystyk ponad nim.
- **Summary w `Flows` powinno być insight railem, nie drugim zestawem głównych kart.** Jeśli `Accumulated / Distributed / Net tilt / Leader pair` dostają ciężkie boxy i dużo pionowego miejsca, zaczynają konkurować z tabelami. Lepszy wzorzec to niski, wspólny rail z krótkim meta copy i równą wysokością wszystkich insightów.
- **`Whale Transfers` korzysta z tej samej zasady co `Flows`: summary ma wspierać feed, nie dominować sekcję.** Najlepiej działa niski rail typu `Scope / Buys / Sells / Lead signal` z krótkimi podpisami. Jeśli summary w whale zaczyna przypominać duże KPI cards, feed poniżej traci hierarchię i całość robi się cięższa wizualnie.
- **W `Whale Transfers` toolbar filtrów działa najlepiej pod summary railem, nie nad nim.** Najpierw użytkownik powinien przeczytać `Scope / Buys / Sells / Lead signal`, a dopiero potem dostać `rows + All / Buys / Sells / Moves` tuż nad tabelą. To daje naturalniejszy przepływ sekcji i nie miesza warstwy insightów z warstwą sterowania.
- **W gęstych tabelach overview data powinna dostać własną kolumnę, jeśli użytkownik ma po niej sortować.** Doklejanie daty pod `From` wygląda oszczędnie, ale utrudnia skanowanie i robi wrażenie pół-funkcji. W `Coinbase Prime Transfers` lepiej zadziałał osobny `Date` column z klikanym sortem i prostszy `From` cell z samym hashem transakcji pod adresem.
- **Nie każda tabela overview potrzebuje `% of supply` jako osobnej kolumny.** W `Coinbase Prime Investors` ten sygnał był wtórny wobec `Balance`, a tylko poszerzał tabelę. Lepiej zostawić ten kontekst w górnych statystykach i utrzymać samą listę wallets bardziej zwartą.
- **Najlepsza spójność dashboardu przychodzi wtedy, gdy wszystkie sekcje tabelowe dzielą ten sam “język rails”.** Jeśli `overview`, `Flows` i `Whale` mają różne nagłówki, inne odsadzenie summary stripów i inny rytm toolbarów, całość wygląda jak kilka osobnych modułów. Warto trzymać wspólny wzorzec: ten sam header z ikoną, ten sam inset summary rail i ten sam control rail pod nim.
- **W głównych wierszach discovery najlepiej zostawić maksymalnie dwa badge’e.** Jeden główny dla encji lub fresh statusu i ewentualnie drugi pomocniczy dla naprawdę ważnego kontekstu (`Coinbase`, `Strategic`) daje dużo lepszą czytelność niż dokładanie `type + cohort + source + profile` naraz. Reszta powinna żyć w drawerze szczegółów.
- **Wallet, który 1:1 forwarduje środki do oznaczonego `Coinbase Prime`, warto oznaczać ręcznie jako `Likely Coinbase Routing Wallet`, ale nie jako twardy `CEX`.** To lepiej oddaje heurystykę: routing/custody proxy dla Coinbase Prime bez nadmiernego udawania pewności, że to oficjalny hot wallet giełdy.
- **Fallback CSV w pipeline musi być odporny na ucięte lub niepełne wiersze.** Explorerowe eksporty potrafią zawierać rekord z samym adresem bez `Balance`, więc parser nie może zakładać, że `row.get("Balance")` zawsze zwróci string. Lepiej normalizować pola defensywnie i raportować liczbę pominiętych uszkodzonych wierszy niż wywalać cały GitHub Actions run.
- **Snapshot musi być domykany przez jedną kanoniczną normalizację po wszystkich mutacjach danych.** Jeśli workflow wykona `generate_flows`, `monitor_whale_transfers` albo `detect_fresh`, a potem nie odpali `sanitize_zro_data.py`, bardzo łatwo o cichy dryf: stare `meta.integrity`, niezsynchronizowane `chains.supply`, rozjazd między `whale_transfer_diagnostics` a realną tabelą i inne stany, które przejdą proste smoke testy.
- **`zro_data.json` i `holders_multichain.json` nie mogą być traktowane jako dwa luźne snapshoty.** Jeśli jeden plik staje się kanonicznym źródłem labeli, typów i fresh metadata, drugi musi być po finalnym pipeline zsynchronizowany do tego samego universe holderów. Inaczej kolejne kroki incremental refreshu i ręczne audyty pracują na dwóch różnych wersjach prawdy.
- **Testy snapshotu powinny sprawdzać zgodność diagnostyki z realnymi rekordami, nie tylko obecność pól.** Samo istnienie `flow_diagnostics` lub `whale_transfer_diagnostics` nie wystarcza; trzeba porównywać liczniki z faktyczną zawartością `flows` i `whale_transfers`, bo dopiero to łapie cichy dryf pipeline’u.
- **Workflow po `sanitize_zro_data.py` powinien mieć jeszcze twardą walidację i stage wszystkich zsynchronizowanych plików.** Jeśli normalize zapisuje też `holders_multichain.json`, a hourly workflow patrzy tylko na `zro_data.json`, drift wróci mimo poprawnego kodu. Bezpieczny wzorzec to: `sanitize_zro_data.py --fail-on-anomaly` → `verify_palace_rules.py` → `npm test` → dopiero commit.
- **Gate po normalizacji powinien failować tylko na problemach, które zostały po naprawie, nie na tych, które sanitizer już skutecznie usunął.** Jeśli `duplicate_records_removed > 0`, ale końcowy snapshot jest już spójny, workflow nie powinien blokować publikacji świeżych danych tylko dlatego, że wejście było brudne. Lepiej failować na pozostałych anomaliach (`chain_balance_anomalies`, brakujących fresh metadata itp.). 
- **`fresh_wallets_missing_last_flow` to dobry wskaźnik jakości, ale niekoniecznie dobry hard blocker dla CI.** Przy ograniczeniach coverage/API można mieć poprawny i użyteczny snapshot z pojedynczym `Fresh Wallet`, dla którego nie udało się odzyskać ostatniego transferu ZRO. To warto raportować i monitorować, ale nie zawsze warto na tym zatrzymywać cały publish pipeline.
- **Log `❌` w CI nie powinien oznaczać “soft skip”.** Jeśli opcjonalny lokalny plik, taki jak `.mempalace-brain.yaml`, nie istnieje na GitHub runnerze, skrypt powinien wypisać jasny `warning/skip`, a nie czerwony pseudo-błąd. Inaczej bardzo łatwo pomylić hałas w logach z prawdziwą przyczyną nieudanego workflow.

## Audyt danych 2026-11-16

- Circulating supply w zapisanym snapshotcie pozostawalo na 252M; odpowiedz CoinGecko wskazala 399,976,127.73. Pipeline zapisuje teraz rynkowe dane i ich osobny czas pomiaru. Odswiezenie walletow nie potwierdza swiezosci ceny, supply ani flowow.
- Retention dla okna flow to max(0, (in - out) / in), ograniczone do 0..1. Historyczne saldo nie moze podbijac retention do kilkuset procent. Normalizacja przelicza rowniez score i bierze aktualne saldo oraz typ z tracked holdera.
- Wycieto 230 z 500 whale rows pomiedzy rozpoznanymi CEX. Dotyczy to rowniez roznych gield. Withdrawal/deposit to kierunek transferu, nie dowod zakupu lub sprzedazy.
- Zweryfikowany on-chain adres 0xb38e8c17e38363af6ebdcb3dae12e0243582891d mial okolo 3 ZRO na Arbitrum zamiast 1,552,327.83. Przyczyna ryzyka: CSV nadpisywal nowsze saldo po pustej/blednej odpowiedzi. Teraz zachowujemy snapshot, oznaczamy coverage i uniewazniamy niepewny cursor.
- Puste wyniki, blad API i niepelna paginacja wymagaja osobnej obslugi. Nie przesuwamy cursorow flow dla nieudanego walleta; wszystkie nieudane zapytania balance nie odswiezaja timestampu. Incremental merge nie odtwarza sald wyzerowanych przez skan.
- Tozsamosc flow zawiera chain i log index, a przy jego braku hash oraz pola transferu. Sam hash gubi wiele zdarzen w jednej transakcji. Cache Actions musi miec nowy klucz na run, inaczej stale odtwarzany jest ten sam plik.
- Daily i hourly korzystaja ze wspolnej concurrency, a po rebase ponawiaja normalizacje i testy przed publikacja. Holder-drop gate porownuje caly poprzedni universe, nie liczbe oznaczonych adresow.
- Buyback share liczymy z sumy miesiecy / total_supply: 2,721,665 ZRO daje 0.2722%, nie zapisane 0.19%. Timeline nie potwierdza wykonania wydarzenia samym uplywem daty; stare governance/mainnet targets sa oznaczone jako niezweryfikowane.
- Kontrola obejmowala snapshot, pipeline i probke balanceOf na ETH/ARB. Nie stanowi pelnego skanu on-chain wszystkich adresow. Stan innych CSV oraz historyczne parametry tokenomics nadal wymagaja niezaleznej aktualizacji zrodel.

## Daily Holder Scan 2026-11-29

- Po HTTP 429 z Alchemy Etherscan oddawal 1000 transferow na strone. Zadanie prosilo o 10000, wiec traktowalo pierwsza strone jako koniec historii. Paginujemy po 1000, wznawiamy po oknie od pelnego bloku granicznego i odrzucamy niepelna historie zamiast nadpisywac poprzednie salda. Stare kursory sa odbudowywane od zera, nie uzywane do naliczania delt.
- Arbitrum przekroczylo poprzedni limit bloku 99 999 999. Nie uzywamy go w skanerze holderow. Pozostale skanery maja osobne zakresy i wymagaja oddzielnej weryfikacji.
- Pusta lista Fresh Wallets moze byc prawidlowym wynikiem. Smoke test sprawdza kanoniczna etykiete, pochodzenie, date i zgodnosc diagnostyki, zamiast wymagac losowej liczby aktywnych portfeli na produkcji.

## Hourly Monitor 2026-12-07

- Hourly Monitor zatrzymywal sie przed skanerami transferow, bo nie powiodlo sie zadne z 552 zapytan o salda. Dzienny skan zalogowal tez `Invalid API Key` z Etherscan. Salda ETH i ARB pobieramy teraz grupami z publicznego RPC przez `balanceOf`, z Etherscan dla brakujacych odczytow i pozostalych sieci.
- Brak lub blad odpowiedzi to nie zerowe saldo. Dopasowujemy odpowiedzi RPC po identyfikatorze, a przy calkowitej awarii Hourly Monitor zglasza ostrzezenie i kontynuuje inne kroki bez nadpisywania sald ani daty ich aktualizacji. Walidacja snapshotu nadal blokuje publikacje przy anomalii.
- Globalne top 500 moze nie obejmowac zadnego posiadacza z istotnym dla nas saldem ARB. Dolaczamy do niego sledzonych holderow z osobnego top 100 Arbitrum, bez zwiekszania limitow skanow pozostalych sieci.

## Dashboard i GitHub Actions 2026-12-17

- Hourly po dlugim Daily startowal z SHA zdarzenia. Rebase dwoch wygenerowanych snapshotow powodowal konflikty mimo wspolnej kolejki. Oba zadania piszace pobieraja master w chwili startu, porownuja HEAD przed publikacja i nie lacza plikow JSON. Gdy master sie zmieni, wynik jest pomijany z ostrzezeniem.
- Blad klucza Etherscan nie jest limitem RPC. Odrzucony klucz pomijamy takze dla URL zbudowanych wczesniej; po blokadzie weryfikacji zatrzymujemy kolejne zapytania do Etherscan w tym procesie. Hourly Monitor z opcja diagnostics sprawdza RPC i odczyt transferow ETH/ARB bez publikacji ani alertow.
- Diagnostyka Actions 50003045769: po odrzuceniu jednego klucza odczyty RPC i transferow przeszly dla ETH i ARB. Oba workflow preferuja teraz ETHERSCAN_API_KEY_2, z pierwszym kluczem jako rezerwowym. Odczyt jednego bloku sprawdza dostep, ale nie potwierdza uzupelnienia historii.
- Cena, salda i Flows maja rozne daty i zakres. Zielony status ceny nie oznacza aktualnych danych on-chain. Pokazujemy czasy i pokrycie osobno, a trend CEX konczymy na ostatnim zaindeksowanym transferze zamiast dopisywac zera za kolejne dni. Zwykle przesuniecia nie sa dodatnim przeplywem.
- Szerokosci kolumn Coinbase definiuje CSS, nie style inline. Kontrola Chrome: trzy zakladki na 11 szerokosciach 320-1366 px, filtry, sortowanie, odtwarzanie URL, szczegoly na telefonie i cena zapasowa przy HTTP 429. Ikony z obcych domen moga byc blokowane przez CSP, dlatego link DeBank dziala bez zewnetrznego obrazka.

## Prywatnosc i publikacja 2026-12-19

- Publiczny Git i GitHub Pages to osobne kanaly. Pages publikuje tylko szesc plikow dashboardu z czystego katalogu. Logika skanerow, notatki oraz pliki stanow pozostaja w repozytorium, ale nie sa potrzebne stronie.
- Przed dodaniem zmian wybieramy konkretne pliki, nie caly katalog. Po git add uruchamiamy python3 scripts/check_public.py --staged (sprawdza indeks i adresy noreply). Dla nowego klonu lokalny hook jest w .githooks/pre-commit. W CI sprawdzamy takze pliki wygenerowane przed zapisem i budowa Pages. Kontrola wzorcow nie zastepuje rotacji ani recznego przegladu.
- Do logow nie przekazujemy surowych wyjatkow z URL, tresci odpowiedzi dostawcow ani wykrytych wartosci. Stare commity moga zawierac dane usuniete z obecnych plikow; incydentow nie dokumentujemy wartosciami sekretow ani prywatnymi adresami.
- Wyszukiwania portfeli zostaja w pamieci przegladarki. Filtry i sortowanie mozna udostepniac w linku. Filtr sieci wybiera aktywne adresy, lecz kwoty netto w rekordach Flows dotycza wszystkich sieci.
- Przy niedostepnosci GitHuba krok sprawdzajacy master ponawia odczyt, ale nie publikuje bez potwierdzenia aktualnej wersji. Nie usuwamy tej kontroli po timeoutach.
