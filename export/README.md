# StrataSQL — patche etapów 5–8

Pliki:

- `stratasql-od-main.patch` — **pełny diff względem aktualnego `main` z GitHuba**
  (`eca92aa` = „Etap 5–8: …”, po `git fetch origin main`): **8 plików, +1230 / −157**,
  zero usunięć. To **etapy 9–11** (pełny `LIKE`/`BETWEEN`/`DISTINCT` w agregacie,
  `min`/`max` po tekście i porządek `BLOB` vs `TEXT`, `NOT BETWEEN`/`LIKE … ESCAPE`/
  `ORDER BY <numer>`/`<agregat>`, quicksort) — reszta etapów 5–8 jest już w `main`.
  Sprawdzone: nałożony (`git apply`) na świeży `origin/main` daje drzewo
  **identyczne bit w bit** z naszym `HEAD` — `git write-tree` po obu stronach daje
  ten sam hash (procedura: `git worktree add --detach /tmp/w origin/main`,
  `git apply …`, `git add -Af`, `git write-tree`).
  Nakładanie: `git pull --rebase` (jeśli Twoja gałąź stoi na starszym `main`) albo
  `git apply export/stratasql-od-main.patch` na `main` = `eca92aa`, potem commit.

- `stratasql-etap8.patch` — pełny diff **etapów 5–8** względem `75fffab` („new")
  w repozytorium StrataSQL: **45 plików, +9955 / −230** (etap 8 dokłada `HAVING`
  i jawną odmowę agregatów na kolumnie tekstowej),
- `stratasql-etap7.patch` — pełny diff **etapów 5, 6 i 7** względem `75fffab` („new")
  w repozytorium StrataSQL: **45 plików, +9578 / −225** (etap 7 dokłada `DISTINCT`,
  `IN`, `LIKE 'prefiks%'`, `LIMIT/OFFSET`, `LIMIT` przy `GROUP BY` oraz trzy poprawki
  porównań: teksty po całej długości, `BLOB` > `TEXT`, skrót z całej wartości),
- `stratasql-etap6.patch` — diff **etapów 5 i 6** (stan po overflow pages,
  **45 plików, +8969 / −183**),
- `stratasql-etap5.patch` — diff samego etapu 5 (stan z 5.4d, **38 plików, +7705 / −138**)
  — zachowany, bo opisuje zamknięty krok;
- `strata-kompilator-bug2-bug8.patch` — diff **kompilatora STRATA** `79c8e35..bf4ae00`
  (4 pliki, 106 linii): BUG #2 (wywołanie w warunku pętli) i BUG #8 (`E2010` na
  duplikat nazwy danych).

Poprawki do etapu 5.4b/5.4d:

1. **BUG #2** — `loop_reg_enter` (`compiler/src/36_loop_opt.core`) skanuje teraz także
   **warunek** pętli, nie tylko ciało; lokalna w `loop db.idx_next() == 1 { n = n + 1 }`
   przestała zamarzać (`4` → `10`). Obejście `_probe_n` usunięte z `core/sql.core`.
2. **BUG #8** — duplikat nazwy danych między modułami (`var`/`buf` dzielą przestrzeń
   nazw) to teraz błąd `E2010`; reproduktor `core/repro_collide.core` jest odrzucany
   przy kompilacji zamiast liczyć `0`.
3. **`UPDATE` nadpisuje komórkę w miejscu** (`bt.in_place_row`), gdy długość rekordu się
   nie zmienia: `page_count` po 191 tys. `UPDATE`-ów spadł z 3433 do 2225 (sqlite3: 1866),
   czas 7,40 s → 6,83 s.
4. **Klucze promowane w węzłach indeksu** (`bt.node_key_swap`, `idx_cmp_sk`): usuwanie
   klucza promowanego podmienia go na następnika bez przebudowy strony węzła. Liczniki
   przed/po: `a_load` 167 873 → 1217, `a_write` 84 542 → 1214. `UPDATE 191k + DELETE 20k`:
   6,83 s → **3,67 s** (6,6× wolniej niż sqlite3, było 13,7×).
5. Nowe pliki: `core/repro_loop_reg.core`, `tools/check_repro.py` (regresje BUG #2/#8/#6,
   wpięte w `make repro`), `tools/check_mass.py` (`make check-mass`).
6. **BUG #10 (5.5b) — `DELETE` na >65 536 wierszy gubił dane**: `unlink_empty`
   osieracał poddrzewo, gdy węzeł tracił ostatnią komórkę, a korzeń mógł trafić do
   freelisty. Naprawa: podmiana wskaźnika na ocalałe dziecko, zwijanie korzenia,
   korzeń nigdy nie jest zwalniany, naprawa separatorów w górę. Regresja:
   `make check-mass` (2 i 3 porcje, kasowanie wszystkiego). Po `DELETE`
   `page_count` == sqlite3 (1847/1847).
7. `sqlsh` mówi, czego brakuje przy otwarciu bazy (brak tabeli `t` / indeksu
   `idx_n`), a `tools/check.py` czyta wyjście z `errors="replace"`.

Zakres etapu 5 w `stratasql-etap5.patch`: enkoder strony (5.0), dziennik i transakcje (5.1),
`INSERT` (5.2), `DELETE`/`UPDATE`/freelist (5.3), wykonawca SQL-a i powłoka `sqlsh` (5.4),
NULL-e (także w kluczach indeksu) i literały `REAL` (5.4b), poprawki 5.4d.

Cztery rzeczy z 5.4b warte uwagi:
1. `WHERE kol IS [NOT] NULL`, `SET kol = NULL`, NULL-e w indeksie (`n_null`, `idx_cmp`) —
   stan bazy i `.dump` zgodne z sqlite3 na 200 005 wierszach.
2. **Naprawa utraty danych w literałach `REAL`**: parser obcinał ułamek do 6 miejsc
   (`100.97812173478` → `100.978121`). Teraz `.dump` jest bajt w bajt jak sqlite3.
3. **Wypis `REAL` jak `%!.15g`** — 15 cyfr znaczących, liczby dokładnie
   (`x = m·2^k`, mnożenie przez 2/5 na cyfrach dziesiętnych, okno 24 cyfr).
   `make check-real` porównuje całą kolumnę: 199 996/200 000 identycznych,
   a 4 różnice to odchyłki samego sqlite3 od poprawnego zaokrąglenia
   (`tools/check_real.py` wypisuje je i sprawdza, że nasz tekst jest poprawny).
4. **Czytnik na plikach pisanych przez SQLite** — cztery błędy wydruku/porządkowania,
   m.in. REAL-e bez części ułamkowej, które SQLite zapisuje jako liczby całkowite
   (`1.0` wychodziło jako `1`), i odwrócona kolejność liczb ujemnych w `ORDER BY`.
5. **Przyczyna SIGSEGV-a w `./build/q`**: nie zmiany 5.4, a kolizje nazw `var`/`buf`
   między modułami (BUG #8, reproduktor `core/repro_collide.core`) — każdy global ma
   teraz prefiks modułu, a `make check-names` pilnuje, by kolizji nie było.

## Co jest w patchu

| plik | rola |
|---|---|
| `core/bt.core` | operacje na B-drzewie: `insert_at`, `in_place_row` (nadpisanie komórki przy `UPDATE`), `del_index_key`, `del_promoted`, `unlink_empty`, freelist, `flush` |
| `core/wr.core` | dziennik rollback, `begin/commit/rollback`, `recover`, `ftruncate`/`msync` |
| `core/sql.core` | parser i wykonawca `INSERT/UPDATE/DELETE`, `BEGIN/COMMIT/ROLLBACK`, predykaty `WHERE` |
| `core/db.core` | `parse_schema` z zerowanym licznikiem nazw i strażnikiem bufora |
| `core/sqlsh.core` | CLI `build/sqlsh <baza> <skrypt>` (czytanie skryptu strumieniowo, bez limitu 64 KiB) |
| `core/pgtest.core`, `core/wr_check.core`, `core/ins_check.core`, `core/dml_check.core`, `core/p1..p4.core`, `core/probe.core` | programy kontrolne |
| `core/repro_buf_f64.core`, `core/repro_braces.core`, `core/repro_collide*.core` | reproduktory błędów kompilatora (BUGS-STRATA #3, #6, #8) |
| `core/repro_loop_reg.core` | reproduktor BUG #2 (lokalna w pętli z wywołaniem w warunku → `10`/`30`/`100`) |
| `tools/check_repro.py` | regresje błędów kompilatora (`make repro`): BUG #2 OK, #8 OK, #6 znany |
| `tools/check_names.py` | strażnik kolizji nazw danych między modułami (`make check-names`) |
| `tools/check_real.py` | wypis `REAL` na 200 000 wierszy vs sqlite3 (`make check-real`) |
| `tools/check_sqlite.py` | czytnik na pliku napisanym przez `sqlite3`: REAL-e zapisane jako całkowite, mieszane typy, NULL-e, wartości skrajne (`make check-sqlite`) |
| `tools/check_page.py`, `check_tx.py`, `check_ins.py`, `check_del.py`, `check_dml.py` | odbiór etapów 5.0–5.4 |
| `docs/PROGRESS.md`, `docs/ZAPIS.md`, `docs/BUGS-STRATA.md` | wyniki, kryteria odbioru, błędy |

## Zastosowanie

```sh
git clone <repo> StrataSQL && cd StrataSQL
git checkout 75fffab
patch -p1 < stratasql-etap5.patch
```

Sprawdzone: patch nakłada się czysto na `75fffab`, a `make build` w świeżym klonie
kończy się w ~0,35 s (10 programów w `build/`).

## Wymagania

- kompilator STRATA **`bf4ae00`** (czyli `79c8e35` + `strata-kompilator-bug2-bug8.patch`);
  `make build STRATA=/ścieżka/do/strata`
- `python3`, `sqlite3` 3.46.1 (wzorzec odniesienia)
- baza wejściowa: `make db` (`tools/gen.py` → `build/bench.db`, 200 000 wierszy)

## Odbiór

```sh
make check        # 18/18 zapytań czytnika zgodnych z sqlite3
make check-page   # 5.0 — 7 kontroli
make check-tx     # 5.1 — 15 scenariuszy
make check-ins    # 5.2 — 12 kontroli
make check-del    # 5.3 — 15 kontroli
make check-dml    # 5.4 — 27 kontroli + 12 kontroli NULL/REAL (stan bazy == sqlite3)
make check-names  # BUG #8 — 0 kolizji nazw danych w żadnej binarce
make check-real   # wypis REAL: 199 996/200 000 identycznych, 4 różnice = odchyłki sqlite3
make check-sqlite # czytnik na pliku pisanym przez sqlite3 (MEM_IntReal, NULL-e, skrajne)
make check-mass   # masowe DELETE (2-3 porcje) i UPDATE — stan == sqlite3, integrity ok
make repro        # regresje BUG #2, #8, #6 + f64 + kursor indeksu 200 000/200 000
```

Ostatni przebieg (5.4d): **wszystkie zielone, bez znanych ograniczeń w wydruku REAL** —
`check-dml` porównuje tekst `val` z sqlite3 i przechodzi. `build/bench.db` nietknięty
(`sha256 ad4ce9a5e323…`), pomiary na kopiach.

Czasy 5.4 (best-of-3, `taskset -c 0`):
`INSERT 5000` 236 ms vs 199 ms `sqlite3` (1,19×), `DELETE 5000` 35 ms vs 14 ms (2,57×),
`UPDATE 1000` 34 ms vs 9 ms (3,81×), `UPDATE 191k + DELETE 20k` **3,67 s vs 0,56 s (6,6×)**.

Rozbiór tego ostatniego (195 tys. wierszy): sam skan 0,017 s, `UPDATE t SET cat='x'`
(klucz indeksu bez zmian) 1,88 s, `UPDATE t SET n=n+1` **3,67 s** — utrzymanie indeksu
to ~12 µs/wiersz (było 26 µs, patrz sekcja o kluczach promowanych).

## Znane braki (etap 5.5)

- brak scalania sąsiednich stron: po `DELETE` strony wychodzą już tyle samo co w sqlite3
  (1847 vs 1847), ale po masowych `UPDATE` ze zmianą klucza indeksu zostaje 2225 vs 1866
- `UPDATE` z indeksem: 7,8× wolniej niż sqlite3 — resztę stanowią zejścia po drzewie
  (`del_index` + `insert_at` + `leftmost_payload`)
- `UPDATE` dzieli liście indeksu i nie wyrównuje ich później (`page_count` 2225 vs 1866);
  dwa liście po ~50 % nie zmieszczą się w jednej stronie — potrzebne balansowanie
  jak `balance_nonroot` (rozlewanie do sąsiadów przy wstawianiu), temat na 5.6
- brak `UNIQUE`, indeksów wielokolumnowych, `AUTOINCREMENT`, `CREATE INDEX` z SQL-a
- wypis `REAL` różni się od sqlite3 w 4 przypadkach na 200 000 i **są to przypadki,
  w których to sqlite3 zaokrągla niepoprawnie** (nasz tekst równa się `"%.15g" % v`);
  dogonienie go wymagałoby portu `sqlite3Fp2Convert10` (patrz `docs/PROGRESS.md`)
