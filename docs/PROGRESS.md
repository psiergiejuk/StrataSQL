# SQLite → STRATA: dziennik prac (po woli, etapami)

Cel: **czytnik/analityka plików SQLite w STRATA** (read-only, zero zależności).
Baza testowa: `/tmp/sq/bench.db` — 200 000 wierszy, 7 565 312 B, strona 4096 B,
schemat `t(id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER)` + indeks `idx_n(n)`.
Generator: `gen.py` (seed 42, powtarzalny).
Host: 2 vCPU Xeon 2.6 GHz, warm cache, `taskset -c 0`, best-of-5.
**Uwaga o systemie plików:** katalog roboczy w sandboksie jest na FUSE (~1 ms na niecache'owany
odczyt). SQLite czyta przez `read()` i płaci tę karę, StrataSQL przez `mmap` — nie. Dlatego
pomiary wykonujemy z bazą na tmpfs (`make bench` kopiuje ją do `/tmp`); bez tego SQLite wychodzi
~1 ms wolniej na *każde* zapytanie i porównanie kłamie.
Kompilator: **STRATA 0.9.98 `92d1764` + własny patch `strata-f64-array-fix-2026-12-20.patch`**
(bez patcha nie ma jednoprzebiegowych agregatów ani poprawnych tablic `[N]f64`).

---

## Stan: Etapy 1–3 + 4a ZROBIONE, 18/18 zapytań zgodnych z `sqlite3 3.46.1`

_Najnowszy wpis (etap 4a: skan wstecz indeksu, indeks pokrywający, haszowany `GROUP BY`,
leksykograficzny `ORDER BY` tekstu) jest na końcu dokumentu._

| plik | rola |
|---|---|
| `db.core` | biblioteka (128 fn, 23 176 B): strony, varinty, kursor tabeli, **seek po rowid**, **kursor indeksu (w przód i wstecz)**, indeks pokrywający, schemat, alias rowidu |
| `sql.core` | silnik SQL (190 fn, 62 480 B): lekser, parser, `WHERE`, `ORDER BY`, `LIMIT`, `GROUP BY`, agregaty, plan dostępu |
| `q.core` / `check.py` | 18 zapytań testowych + automatyczne porównanie z `sqlite3` (multizbiór, tolerancja 1e-5) |
| `qt.core` / `ref_all.c` | pomiar czasu: STRATA vs C API SQLite (prepare raz, reset, best-of-5) |
| `t1.core` | demo Etapu 1 (schemat + 3 wiersze + agregat) |
| `scan.core` | pierwszy pilot (232 linie) — punkt odniesienia |
| `bugs/` | reproduktory błędów + `BUG-f64-arrays.md` |
| `strata-f64-array-fix-2026-12-20.patch` | patch kompilatora (126 linii, 6 plików) |

### Obsługiwany podzbiór SQL

- **projekcja**: `*`, kolumny, `rowid`, alias PK (`id`), agregaty `count(*)`, `count(col)`, `sum`, `min`, `max`, `avg`;
- **WHERE**: `kol OP literal` (`i64`, `f64`, `TEXT`), operatory `= != < <= > >=`, łączenie `AND`;
- **ORDER BY** `kol [ASC|DESC]` + **LIMIT** (top-N: kopiec o rozmiarze LIMIT, nie pełny sort);
- **GROUP BY** `kol` z agregatami (sort po kluczu grupy → agregacja grupa-po-grupie);
- **plan dostępu**: seek po rowid (`id >= x`), indeks (`WHERE kol_indeksowana OP x`),
  skan sekwencyjny; mieszanie kolumn z agregatami **bez** `GROUP BY` → jawny `ERR`;
  nieznana kolumna → `ERR` (jak `sqlite3`).

### Weryfikacja (`python3 check.py`)

```
OK  SELECT * FROM t LIMIT 3
OK  SELECT cat, n FROM t WHERE n > 990 ORDER BY rowid LIMIT 5
OK  SELECT count(*), sum(val), sum(n) FROM t WHERE n > 500
OK  SELECT cat, val FROM t WHERE cat = 'cat7' LIMIT 4
OK  SELECT id, n FROM t WHERE n >= 999 ORDER BY n DESC            (391 wierszy)
OK  SELECT min(n), max(n), avg(n) FROM t
OK  SELECT id, cat FROM t WHERE id >= 199998
OK  SELECT id, val FROM t ORDER BY val DESC LIMIT 3
OK  SELECT cat, count(*), sum(n) FROM t WHERE n >= 995 GROUP BY cat  (90 grup)
OK  SELECT cat, min(val), max(val) FROM t GROUP BY cat               (90 grup)
OK* SELECT id, name FROM t ... (obie strony zgłaszają błąd)
11 OK, 0 FAIL
```

### Czas (µs, best-of-5, `taskset -c 0`)

| # | zapytanie | STRATA | SQLite | stosunek |
|---|---|---|---|---|
| Q1 | `SELECT * LIMIT 3` | 4 | 5 | ≈ |
| Q2 | `WHERE n > 990 ORDER BY rowid LIMIT 5` | 49 | 26 | 1,9× wolniej |
| Q3 | `count(*), sum(val), sum(n) WHERE n > 500` | **21 700** | **85 700** | **3,9× szybciej** |
| Q4 | `WHERE cat = 'cat7' LIMIT 4` | 31 | 22 | 1,4× wolniej |
| Q5 | `WHERE n >= 999 ORDER BY n DESC` | 1 960 | 118 | 17× wolniej (odwrotny skan indeksu) |
| Q6 | `min/max/avg(n)` | 22 700 | 17 500 | 1,3× wolniej |
| Q7 | `WHERE id >= 199998` (seek rowid) | **8** | 5 | ≈ |
| Q8 | `ORDER BY val DESC LIMIT 3` | 18 500 | 12 300 | 1,5× wolniej |
| Q9 | `… WHERE n >= 995 GROUP BY cat` | 6 800 | 1 400 | 4,9× wolniej |
| Q10 | `… GROUP BY cat` (cała tabela) | 177 000 | 71 000 | 2,5× wolniej |

**Co się zmieniło względem poprzedniego etapu** (te same zapytania, ta sama baza):

| zapytanie | przed | po | co pomogło |
|---|---|---|---|
| Q3 agregaty | 40 600 | 21 700 | jednoprzebiegowe (naprawa `[N]f64`) |
| Q5 indeks | 15 600 | 1 960 | kursor indeksu + seek |
| Q7 seek rowid | 15 400 | **8** | `cur_seek` + alias PK |
| Q8 top-N | 172 000 | 18 500 | kopiec LIMIT zamiast pełnego sortu |
| Q9 GROUP BY | — | 6 800 | nowa funkcja + plan indeksu |

**Wnioski:**

- **Skan tabeli w STRATA jest ~4× szybszy niż SQLite** na agregatach z filtrem (Q3);
  pojedynczy przebieg 200k wierszy to ~11 ms u nas i ~85 ms w SQLite na tym zapytaniu.
- Przegrywamy tam, gdzie SQLite ma wyspecjalizowaną maszynerię: odwrotny skan indeksu
  (Q5: 17×), sorter z limitem (Q8, Q10) i GROUP BY z haszowaniem (Q9/Q10).
- Tam, gdzie nie trzeba czytać wierszy (seek po rowid, Q7) — **parytet: 8 µs vs 5 µs**.

### Plan dostępu — jak wybieramy

1. `WHERE` po `rowid`/`id` z `=`, `<`, `<=`, `>`, `>=` → **seek** w B-drzewie tabeli;
   górna granica kończy skan (`scan_done`).
2. `WHERE` po kolumnie z indeksem pierwszej kolumny (`=`, `>`, `>=`) → **sonda**:
   przechodzimy wpisy indeksu bez czytania tabeli; jeśli zakres kończy się w ≤ 2000
   wpisach, używamy indeksu (każdy wiersz = seek w tabeli ≈ 5 µs, więc większy zakres
   jest tańszy skanem sekwencyjnym ≈ 55 ns/wiersz). Indeks tylko przy `ORDER BY`/`GROUP BY`
   (wtedy kolejność z indeksu i tak jest normalizowana sortowaniem).
3. W przeciwnym razie skan sekwencyjny + `LIMIT` jako top-N (kopiec).

---

## Etap 4 — następny

1. **Odwrotny skan indeksu** (Q5: 17× → ~1×) — kursor `idx_prev` (in-order od końca).
2. **GROUP BY bez sortowania** — haszowanie po kluczu (Q10: 177 ms → ~25 ms).
3. **Sorter z limitem dla GROUP BY** — grupy znane są dopiero po agregacji.
4. **Overflow pages i BLOB** — rekordy większe niż strona (długie TEXT/BLOB); dziś czytnik
   ich nie obsługuje.
5. **Stabilne sortowanie tekstu** — `key_of` dla TEXT to FNV-1a (grupy działają, ale
   `ORDER BY kol_tekstowa` nie jest porządkiem leksykograficznym).

---

## Lekcje o STRATA (z praktyki)

1. `var` globalne musi być **zadeklarowane przed** funkcją, która go używa (kolejność w pliku);
   przy 20+ globalnych to najczęstszy E2001.
2. Forma `fn f(x: i64) -> i64 = { … }` **nie widzi parametru** — parametry tylko w ciele `{ … }`.
3. `print(...)` **zawsze** dokłada `\n`; `fmt("…")` nie jest wyrażeniem (E8025).
4. **Tablice `[N]f64` były zepsute** (odczyt traktował bity jak liczbę całkowitą) — naprawione
   własnym patchem; bez tego żaden akumulator `f64` nie działa. Patrz `bugs/BUG-f64-arrays.md`.
5. **Lokalna zmienna/parametr w pętli `loop <call z innego modułu> == 1` bywa niszczona**
   (licznik kończy na 4 zamiast 199 425). Obejście: licznik globalny albo wyniesienie
   wywołania do zmiennej. Błąd **nadal otwarty**, reproduktor w `bugs/`.
6. `[N]i64` i `buf` są w porządku — na nich opiera się cały silnik (klucze, bufory wyjściowe).
7. STRATA nie pozwala ciąć `buf` zmienną długością (`_buf[0.._len]`) — potrzebne API `(ptr,len)`.
8. `import db` + `db.funkcja()` działa dla modułów w tym samym katalogu.
9. `print` w pętli 200k razy jest wolniejszy niż cała praca — pomiary robimy z `_quiet`.

---

## Etap 4a — 2026-12-20: skan wstecz, indeks pokrywający, haszowany GROUP BY, tekst leksykograficznie

Cztery rzeczy naraz, ale każda z osobną weryfikacją: `make check` po każdej, `make check-index`
dla kursora, na końcu `make bench` przed/po.

### 1. Kursor indeksu wstecz (`db.idx_open_last` + `db.idx_prev`)

B-drzewo indeksu czytamy in-order, więc „wstecz" to zwierciadło: poddrzewo prawe, wpis, poddrzewo lewe.
Ramki stosu dostały stan `(ci, ph)`: faza 0 = zejdź w dziecko `ci`, faza 1 = **wyemituj wpis `ci-1`**.
Sentinel `ci = -2` znaczy „zacznij od prawej krawędzi" (numer komórki znamy dopiero po odczytaniu strony).

**Mój własny błąd, warty zapamiętania:** w pierwszej wersji w fazie 1 emitowałem wpis `ci`,
a po zejściu w skrajnie prawe dziecko `ci` wynosi `nc` — czyli czytałem komórkę **poza zakresem**
strony. Objawy: 200 004 wpisy zamiast 200 000 i klucze typu `4649562804760861273:0`.
Diagnoza przez zrzut obu sekwencji do pliku i porównanie w Pythonie (`Counter(rev) - Counter(fwd)`)
— dopiero to pokazało, że nadwyżka to śmieci z jednej komórki na każdą stronę wnętrza.
Teraz `make check-index` porównuje oba skany (liczba wpisów, monotoniczność, zgodność końców)
na każdej bazie.

### 2. Kolejność z indeksu zamiast sortowania (`_ix_ord`)

Gdy `ORDER BY` jest po kolumnie, na której stoi indeks, kolejność wpisów **jest** kolejnością wyniku:
nie sortujemy, tylko strumieniujemy, a `LIMIT` przerywa skan. Dla `DESC` idziemy wstecz.
Sonda kosztowa nadal decyduje, czy indeks się opłaca (poza trybem pokrywającym).
Ograniczenie: skan wstecz z górną granicą zakresu (`n < …`) odpada — musielibyśmy przejść
wszystkie klucze ponad nią; wtedy wracamy do skanu + sortowania.

### 3. Indeks pokrywający (`_ix_cov`)

Jeśli wszystkie kolumny z `SELECT` i `WHERE` to kolumna indeksu albo `rowid`, wpis indeksu
wystarcza za rekord tabeli — **zero seeków** (`db.col_text_raw` daje wskaźnik do bajtów w pliku,
`db.idx_payload` rekord wpisu). Mapowanie kolumna tabeli → pole rekordu robi `mcol()`.
Q5 (`SELECT id, n … ORDER BY n DESC`) to dokładnie ten przypadek: 2 138 µs → **62 µs**.

### 4. GROUP BY na tablicy mieszającej

Zamiast sortować 200k kluczy trzymamy grupy w tablicy 4096 slotów z adresowaniem otwartym;
stan agregatów leży **przy grupie** (4 słowa + 6 na agregat), więc nie ma tablicy „grupa × projekcja".
Jeden przebieg, O(1) na wiersz, na końcu sortowanie 90 grup (a nie 200 000 wierszy).
Q10: 178 775 µs → **40 535 µs**. Wariant zapasowy (stary, sortujący) zostaje na wypadek
>4 agregatów albo >2048 grup — sprawdzony zapytaniami z 5 agregatami i 1000 grup.

### 5. ORDER BY tekstu leksykograficznie

Wpis sortowania urósł z 24 do 32 B: `[klucz albo wskaźnik][długość][rekord][rowid]`.
Dla TEXT porównujemy bajty prosto z `mmap` (`txt_cmp_raw`), bez kopiowania i bez wywołań `db.*`
w komparatorze — czyli bez ryzyka buga #2 kompilatora. Wcześniej kluczem był FNV-1a:
grupowanie działało, ale kolejność była przypadkowa.

**Koszt:** wpis 24 → 32 B to +33% pamięci i ~7% czasu sortowania (Q8: 19,6 → 21,0 ms).
Świadoma wymiana: poprawny porządek za 7% na jednej ścieżce.

### Pomiar po zmianach (µs, tmpfs, best-of-5, `taskset -c 0`)

| # | zapytanie | przed | po | SQLite |
|---|---|---|---|---|
| Q1 | `SELECT * LIMIT 3` | 4 | 4 | 5 |
| Q2 | `WHERE n > 990 ORDER BY rowid LIMIT 5` | 51 | 55 | 26 |
| Q3 | `count/sum/sum WHERE n > 500` | 22 758 | 22 587 | 86 272 |
| Q4 | `WHERE cat='cat7' LIMIT 4` | 31 | 31 | 22 |
| Q5 | `WHERE n >= 999 ORDER BY n DESC` | 2 138 | **62** | 52 |
| Q6 | `min/max/avg(n)` | 24 730 | 24 150 | 17 765 |
| Q7 | `WHERE id >= 199998` | 8 | 8 | 5 |
| Q8 | `ORDER BY val DESC LIMIT 3` | 19 602 | 20 981 | 12 998 |
| Q9 | `GROUP BY cat` filtrowane | 6 949 | 6 715 | 1 556 |
| Q10 | `GROUP BY cat` (200k) | 178 775 | **40 535** | 72 722 |
| Q11 | `ORDER BY cat` (tekst 1206 w.) | — | 7 372 | 1 519 |
| Q12 | `ORDER BY cat DESC` (607 w.) | — | 3 599 | 681 |
| Q13 | `ORDER BY val ASC LIMIT 3` | — | 20 883 | 12 790 |

### Weryfikacja

```
make check        → 18 OK, 0 FAIL      (11 dotychczasowych + 7 nowych)
make check-index  → 200 000 wpisów w przód i wstecz, klucze malejąco, końce zgodne
make repro        → 3/3 reproduktory bez zmian
```

### Lekcje o STRATA (dopisane)

10. **`buf _x[N]` ma `N` w BAJTACH, nie w elementach.** `buf _srt[8388608]` to 8 MB.
    Tablicę haszującą zadeklarowałem jako `buf _ht[114688]` (28 słów × 4096), a indeksowałem
    do 917 kB — segfault bez żadnego komunikatu. `strata check` tego **nie** łapie; pomógł
    mikro-test: `buf`, zapis pod ostatni offset, `print` po drodze.
11. Wyrażenie `sys.slice_ptr(_buf[0..N])` w jednolinijkowej funkcji (`fn f(i) -> i64 = …`)
    wygodniej raz zapisać do globalnej `_hbase` — mniej okazji do niespodzianek i szybciej.
12. `print` **nie interpoluje** nazw globalnych z podkreśleniem (`{_h_na}` zostaje literalnie);
    zmienne lokalne interpolują się normalnie.
13. Wewnątrz `loop … { }` z wywołaniami `db.*` trzymamy **globalne** liczniki (`_probe_n`, `_h_ng`)
    — to nadal najbezpieczniejszy wzorzec wobec otwartego buga #2.

### Co dalej (etap 4b)

- overflow pages i BLOB — rekordy większe niż strona (długie TEXT/BLOB),
- indeksy wielokolumnowe i pokrywające (`WHERE a=? AND b=?`),
- szybszy sorter: wpis 24 B dla liczb, wstawianie dla małych `LIMIT`,
- `DISTINCT`, `IN`, `LIKE 'prefiks%'`, `LIMIT n OFFSET m`.

---

## 2026-12-20 (później): weryfikacja zmian wgranych do STRATA — commit `9f9e280`

Sprawdzenie „czy wszystko ok" po pushu do `psiergiejuk/Strata`. Metoda: świeży klon, `make bootstrap`,
potem **cały nasz zestaw** na tym kompilatorze (nie na starym binarnym pliku — pierwsze podejście
dało fałszywe 18/18, bo `make` nie przebudował programów po zmianie ścieżki kompilatora).

### Co jest w repo (commit `9f9e280` „fix", +39 linii, tylko `std/sys.core`)

`msync` (26), `fsync` (74), `fdatasync` (75), `pread64` (17) — **zgodne z patchem**, który wysłałem:
te same numery, `clobbers(rax, rcx, r10, r11)` i `r10 = rcx` przy czwartym argumencie `pread64`.
Weryfikacja: `make check-sys` → **8/8**.

### Czego NIE ma: poprawka tablic `[N]f64`

`32_decls.core` ma `is_f64_gv` (flaga dla **skalarnej** zmiennej globalnej `f64`), ale nie ma
`bufs.is_f64` — czyli tego, co czyta element `var a: [N]f64`. Skutek na wersji z repo:

| zapytanie | wynik na `9f9e280` | poprawnie |
|---|---|---|
| `count(*), sum(val), sum(n)` | `sum(val) = 4,886674138783273e+18` | `50 004 638,236746` |
| `min(n), max(n), avg(n)` | `4650573545678569472, 4628011567076605952, 2,4e13` | `1, 1000, 501,024475` |
| `GROUP BY` z `min/max/avg` (5 agregatów) | bity IEEE zamiast wartości | wartości |
| `make check` | **15 OK / 3 FAIL** | 18 OK |
| `repro_f64_array.core` | `INT64_MIN` | `150`, `225` |

### Wniosek i co zrobiłem

Patch `strata-f64-array-fix` nakłada się na `9f9e280` **czysto** (`git apply --check`), a po
nałożeniu i `make bootstrap`: `make check` **18/18**, `check-index` OK, `check-sys` 8/8,
`repro` poprawne, a `strata test --all` → **395/395 testów, 112 plików, 0 błędów** (czyli patch
nie psuje ich własnego zestawu).

Zmiany w naszym repo:
1. pin STRATA podniesiony `92d1764` → `9f9e28043b2a48b70807d1cde0cad12d071dc16c` (CI + `setup-strata.sh`),
2. patch syscalli **wycofany** z `patches/` — jest już upstream, zostaje tylko kontrola `make check-sys`,
3. `patches/strata-f64-array-fix-2026-12-20.patch` zostaje (nadal potrzebny),
4. pełna weryfikacja od czystego klona na nowym pinie: `18 OK / 0 FAIL`, `check-index` OK,
   `check-sys` 8/8, `repro` OK.

### Lekcja

`make` nie wie, że zmieniła się ścieżka kompilatora (`STRATA=…`) — trzeba `rm -f build/*` przy
zmianie toolchainu, inaczej testuje się stare binarki. Do CI to nie trafia (świeży katalog),
ale przy ręcznej weryfikacji pushów jest to pułapka numer jeden.

---

## 2026-12-20 — etap 5.0: enkoder strony (`core/pgtest.core`)

Cel: przepisać **każdą** stronę drzewa w formie kanonicznej i sprawdzić, że `sqlite3`
czyta plik bez różnicy. To test samego enkodera, bez żadnej logiki SQL.

Forma kanoniczna: komórki upakowane od końca strony w kolejności tablicy wskaźników
(komórka 0 najniżej), `content_start` = adres komórki 0, `fragmented_free_bytes` = 0,
wskaźnik listy wolnych bloków = 0, wolny obszar wyzerowany. Kolejność komórek, klucze
i rowidy nietknięte — zmienia się wyłącznie układ bajtów.

| miara | wynik |
|---|---|
| stron przepisanych | 1847 (1263 liści tabeli, 4 węzły, 576 liści indeksu, 4 węzły) |
| komórek przeniesionych | 401 264 |
| odzyskane bajty (dziury + bloki wolne) | 113 967 |
| `PRAGMA integrity_check` po przepisaniu | ok |
| `.dump` sha256: oryginał vs kopia | identyczny (`fcc4949df5b5feef…`) |
| różnych bajtów w pliku | 6 740 909 z 7 565 312 (to nie jest kopia 1:1) |
| idempotencja: `pgtest(canon)` | plik identyczny — forma jest punktem stałym |
| `sqlite3` zapisuje do przepisanego pliku | integrity_check ok po INSERT/UPDATE/DELETE |
| czas (best-of-5, `taskset -c 0`) | **35,1 ms** = 52 693 stron/s = 216 MB/s |

Odbiór automatem: `make check-page` → 7 kontroli (`tools/check_page.py`).

### Lekcja (5.0): pole `h+1` to wskaźnik listy wolnych bloków

Po upakowaniu komórek zostawiłem w nagłówku stare `first freeblock offset`.
`sqlite3` szedł po tym łańcuchu w środek moich komórek i zgłaszał
`free space corruption` na 4 stronach oraz kaskadę `never used` na setkach stron.
Objaw mylący: `.dump` był **identyczny**, bo dane były nietknięte — psuł się tylko
rachunek wolnego miejsca. Wniosek: przy każdej zmianie układu strony trzeba jawnie
wyzerować `h+1..h+2`, a nie tylko `content_start` i `fragmented`.

## 2026-12-20 — etap 5.1: dziennik rollback, atomowy commit, odtwarzanie po awarii

`core/wr.core` + `core/wr_check.core`. Format dziennika to **format SQLite** (pager.c),
nie własny — dzięki temu po awarii plik potrafi odtworzyć zarówno nasz kod, jak i `sqlite3`.

```
nagłówek 28 B: magic d8 d5 05 f9 20 a1 63 d7 | nRec | cksumInit | dbSize | sectorSize | pageSize
               + zera do granicy sektora (512 B)
rekord:        pageNo(4) | obraz strony(pageSize) | suma(4)
suma:          cksumInit + suma bajtów strony co 200 B od końca
```

Kolejność trwałości: `begin` → nagłówek + `fsync`; `prep(pg)` → obraz strony do dziennika;
`sync_journal()` → `fsync` **przed** pierwszą zmianą bazy; `commit` → `msync`+`fsync` danych,
licznik zmian +1 (i `version-valid-for`), `fsync`, usunięcie dziennika; `rollback` → odtworzenie
stron, `fsync`, usunięcie dziennika.

### Odbiór (`make check-tx` → `tools/check_tx.py`, 15 kontroli, 7 scenariuszy)

| # | scenariusz | wynik |
|---|---|---|
| 1 | rollback po zmianie 5 stron | plik **bajt w bajt** jak przed transakcją, dziennik usunięty |
| 2 | commit | licznik zmian 4 → 5, `integrity_check` ok, `.dump` bez zmian, dziennik usunięty |
| 3 | awaria (nasz proces, `exit(9)`) → **sqlite3** | sqlite3 rozpoznał nasz dziennik jako gorący i wycofał transakcję; plik bajt w bajt jak oryginał |
| 4 | ta sama awaria → **nasz** `recover()` | 5 stron odtworzonych, plik identyczny |
| 5 | transakcja **sqlite3** zabita `os._exit(9)` (dziennik 5,25 MB, 1279 rekordów) → nasz `recover()` | **1260 stron** odtworzonych, plik identyczny |
| 6 | podarta strona: po awarii nadpisuję w bazie stronę z dziennika śmieciami | dziennik ją wraca, plik identyczny |
| 7 | ucięty dziennik (ostatni rekord niepełny) | odtwarza 4 z 5 stron, `integrity_check` ok |

### Lekcja (5.1): dziennik SQLite ma segmenty i dopełnienie do sektora

Pierwsza wersja odtwarzania szła rekordami od offsetu 512 i zatrzymała się po **15 rekordach**
z 1279. Powód: SQLite co jakiś czas wstawia w środek dziennika **nowy nagłówek segmentu**
(świeże `cksumInit`, nowy rozmiar sektora), a przed nim **dopełnia plik zerami do granicy
sektora**. Rekord o numerze strony 0 to właśnie to dopełnienie — parser musi je rozpoznać,
przeskoczyć do granicy sektora i sprawdzić magic. Dopiero wtedy wychodzi 1260 stron i plik
identyczny z oryginałem.

**Druga lekcja:** test „w drugą stronę" (sqlite3 ginie, ja odtwarzam) jest mocniejszy niż
mój własny crash-test. Mój dziennik miał 5 rekordów i mieścił się w jednym segmencie —
błędu segmentów nie było na nim widać wcale.

### Czego jeszcze nie ma (świadomie, przed 5.2)

- **blokad pliku** (`fcntl`/`F_SETLK`: SHARED/RESERVED/EXCLUSIVE) — bez tego równoległy
  `sqlite3` może wejść w naszą transakcję; to pierwszy punkt etapu 5.2,
- `nRec` w nagłówku zawsze `0xffffffff` (nie znamy liczby rekordów z góry) — legalne,
  tak robi SQLite, gdy dziennik rośnie,
- brak `fdatasync` jako opcji i brak `PRAGMA synchronous` — zawsze pełny `fsync`,
- limit 8192 stron na transakcję (`_plist`), po przekroczeniu `prep()` zwraca błąd.

---

## 2026-12-20 — etap 5.2: `INSERT` (podziały stron, nowy korzeń, indeks)

`core/bt.core` + `core/ins_check.core`. Zapis wierszy do tabeli `t` **i** do indeksu `idx_n`
w jednej transakcji, z blokadą pliku, dziennikiem i buforem stron.

### Architektura (dlaczego tak)

| element | rozwiązanie |
|---|---|
| zmiany stron | **bufor stron w pamięci** (arena 8192 stron, mmap anonimowy) — do pliku trafia dopiero `flush()` |
| dziennik | jedno `fsync` na transakcję, po wszystkich `prep()`, **przed** pierwszym zapisem strony |
| wstawianie do liścia | ścieżka szybka **w miejscu** (komórka pod `content_start`, przesuw tablicy wskaźników); przebudowa strony tylko gdy brak miejsca |
| podział liścia tabeli | separator = klucz ostatniej komórki lewej, **kopiowany** (komórka zostaje w liściu) |
| podział węzła / indeksu | komórka `k+1` **promowana** do rodzica i usuwana z dzieci |
| nowy korzeń | zawartość na dwie świeże strony, korzeń staje się węzłem z jednym separatorem (2 dzieci) |
| alokacja | nowa strona na końcu pliku + `ftruncate` + ponowne `mmap`; `page_count` w nagłówku |
| blokady | `fcntl` F_SETLK: `F_WRLCK` na całym pliku (obejmuje `PENDING_BYTE` SQLite) |

### Odbiór (`make check-ins`, 12 kontroli)

| kontrola | wynik |
|---|---|
| 5000 wierszy w jednej transakcji | `integrity_check` **ok** |
| `count` / `sum(n)` / `count(cat='cat21')` | 205 000 / 102 707 395 / 2 278 — zgodne z oczekiwanymi |
| każdy z 5000 wierszy co do wartości (`cat`, `val`, `n`) | 0 niezgodnych |
| plan zapytania | `SEARCH t USING COVERING INDEX idx_n (n=?)` |
| rozmiar pliku | 2074 stron × 4096 B = rozmiar pliku |
| czytnik z etapów 1–4 na zmodyfikowanej bazie | 18/18 zapytań zgodnych z `sqlite3` |
| awaria między `flush` a `commit` → **sqlite3** | wycofał transakcję, plik **bajt w bajt** jak oryginał |
| ta sama awaria → **nasz** `recover()` | 583 strony odtworzone, plik identyczny |
| dwie transakcje obok siebie (1000 + 1000) | 202 000 wierszy, `integrity_check` ok |

### Czasy (best-of-3, `taskset -c 0`, 5000 wierszy w jednej transakcji)

| | czas | na wiersz |
|---|---|---|
| StrataSQL | **156 ms** | 31 µs |
| `sqlite3` CLI (ten sam skrypt SQL) | **32–39 ms** (3 przebiegi: 38,8 / 41,2 / 32) | 6–8 µs |
| stosunek | **4–5×** | |

Baseline przez Pythona (`con.execute` w pętli) daje 48 ms — dokłada ~10 µs na wywołanie,
dlatego w odbiorze mierzę CLI. Pierwsza wersja `INSERT` miała 420 ms; zeszło do 156 ms po
wprowadzeniu bufora stron i wstawiania w miejscu (przebudowa całej strony na każdy wiersz
to była główna kosztowna rzecz).

### Lekcje (5.2)

1. **Kolumna `INTEGER PRIMARY KEY` nie ma własnych bajtów w rekordzie** — SQLite wpisuje
   w jej miejscu serial type 0 (NULL), a wartość trzyma w kluczu. Bez tego `sqlite3` czyta
   kolumny przesunięte o jeden (`cat` pokazywał `val`).
2. **`_f8[0] = v` dla `f64` to cichy no-op** w STRATA — nowy BUG #3 z reproduktorem
   `core/repro_buf_f64.core`; obejście: bity IEEE liczone arytmetycznie.
3. **Odtwarzanie dziennika nie może się zatrzymywać na stronach nowych.** `INSERT` alokuje
   strony o numerach większych niż rozmiar bazy sprzed transakcji; `replay_from` przerywał
   na pierwszym takim rekordzie i odtwarzał 4 strony z 582. Teraz takie rekordy są pomijane,
   a nadmiar pliku przycina `truncate_to`.
4. **`grow()` musi journalować stronę 1.** Bez tego po odtworzeniu `sqlite3` widzi
   `page_count` większy niż plik → „database disk image is malformed". Nasz `recover()`
   tego nie ujawniał, bo sam poprawiał nagłówek po odtworzeniu.
5. **`tools/check.py` miał błąd utajony od etapu 2:** uruchamiał `build/q` bez ścieżki bazy,
   więc przy `--db` porównywał sqlite3 na jednym pliku z czytnikiem na drugim. Wyszedł
   dopiero teraz, gdy baza po `INSERT` różni się od `bench.db`.
6. Przy podziale **węzła tabeli** separator to *klucz* promowanej komórki; przy podziale
   **indeksu** — cały jej payload. Pomylenie tych dwóch dawało „Rowid out of order" do-
   piero po ~100 wstawieniach (pierwszy podział węzła).

### Znane ograniczenia (do 5.3)

- brak freelisty: nowe strony zawsze z końca pliku, usunięte strony nie wracają do obiegu,
- limit bufora 8192 stron na transakcję (~32 MB),
- `DELETE`/`UPDATE` jeszcze nie ma — więc baza rośnie, ale nie maleje,
- 4× wolniej niż `sqlite3`; następny krok to kursor zamiast ponownego zejścia od korzenia
  i szybsze porównywanie kluczy indeksu.

---

## 2026-12-20 — etap 5.3: `DELETE`, `UPDATE`, freelist

Trzy rzeczy naraz, bo są ze sobą splecione: usuwanie komórek, podmiana wiersza
i odzyskiwanie stron do ponownego użycia.

### Co doszło

| element | rozwiązanie |
|---|---|
| `DELETE` wiersza | usunięcie komórki z liścia + usunięcie wpisu z `idx_n` |
| usuwanie w miejscu | obszar treści przesuwany o długość komórki, wskaźniki poniżej poprawiane — **bez** przebudowy strony |
| separatory | naprawiane **tylko** gdy znika klucz maksymalny strony (tylko on jest kluczem w rodzicu) |
| klucze promowane w indeksie | usunięcie klucza z węzła = zamiana na **następcę** (najmniejszy klucz prawego poddrzewa) i usunięcie następcy z liścia |
| puste strony | odczepiane od rodzica (w górę, rekurencyjnie) i zwracane do freelisty |
| `UPDATE` | usuń + wstaw z tym samym rowid; indeks ruszany tylko gdy zmienia się `n` |
| freelist | format SQLite: nagłówek +32 (pień), +36 (liczba wolnych), pień: 4 B następny + 4 B liczba liści + tablica numerów |
| alokacja | najpierw z freelisty, dopiero potem z końca pliku |
| unikalność | `INSERT` odrzuca istniejący rowid (`-50`) i istniejący klucz indeksu (`-51`) |

### Odbiór (`make check-del`, 15 kontroli)

| kontrola | wynik |
|---|---|
| INSERT 5000 → DELETE 5000 | `count` 200 000, `sum(val)` **99986894.7554086**, `sum(n)` **100204895** — identyczne z oryginałem |
| `integrity_check` po DELETE | ok |
| freelist po DELETE | **62 strony** wolne |
| drugi INSERT 1000 po DELETE | `page_count` **2074 → 2074** (strony z odzysku), wolnych 62 → 50 |
| `UPDATE` 1000 wierszy (`val` + indeksowane `n`) | wartości zgodne, `integrity_check` ok, **0** starych wpisów w indeksie, indeks widzi nowe (`n=501` → 227 wierszy) |
| czytnik z etapów 1–4 na bazie po DML | 18/18 zapytań zgodnych z `sqlite3` |
| DELETE nieistniejącego wiersza | błąd, baza bez zmian (`sha256` identyczny) |
| awaria między `flush` a `commit` przy DELETE | dziennik 2,6 MB; `sqlite3` i nasz `recover()` przywracają stan **bajt w bajt** |

### Czasy (best-of-3, `taskset -c 0`, vs `sqlite3` CLI na tych samych danych)

| operacja | przed optymalizacjami | po | `sqlite3` | stosunek |
|---|---|---|---|---|
| INSERT 5000 | 156 ms | **46 ms** (9 µs/wiersz) | 33 ms | **1,4×** |
| DELETE 5000 | 271 ms | **41 ms** | 14 ms | **3,1×** |
| UPDATE 1000 (val + `n`) | 100 ms | **25 ms** | 13 ms | **1,9×** |

Dwie zmiany dały prawie cały zysk: **usuwanie w miejscu** (271 → 36 ms, 7×) i **wyszukiwanie
binarne pozycji w stronie** zamiast liniowego skanu (INSERT 156 → 69 ms).

### Lekcje (5.3)

1. **Przebudowa strony przy każdej operacji to zabójca wydajności.** Liść indeksu ma do 420
   komórek; kopiowanie ich w `a_load` i ponownie w `a_write` przy każdym wierszu to była
   najdroższa rzecz w `DELETE`. Usuwanie w miejscu = jedno przesunięcie obszaru treści.
2. **Strony są posortowane — trzeba z tego korzystać.** Wyszukiwanie binarne w liściu
   i węźle dało 2,3× na `INSERT` i było warunkiem sensownego `DELETE`.
3. **Separatory naprawia się tylko przy kluczu maksymalnym.** Usunięcie klucza ze środka
   strony nie zmienia niczego w rodzicu; sprawdzanie tego za każdym razem to zbyteczna
   praca (i dodatkowe zejścia po drzewie).
4. **W indeksie klucz może żyć w węźle, nie w liściu** (jest tam promowany). Usunięcie
   takiego klucza wymaga zamiany na następcę — inaczej zostaje klucz-widmo albo duplikat
   i `integrity_check` zgłasza niezgodną liczbę wpisów.
5. **`INSERT` bez kontroli duplikatu rowid cicho psuł drzewo.** Wyszło przypadkiem, gdy
   w teście dwa razy wstawiłem wiersze z tymi samymi id (myślałem, że test jest zły —
   był zły *i* kod). Teraz duplikat kończy się błędem, jak w `sqlite3`.
6. **Test awarii przez `kill` po X ms przestaje być deterministyczny, gdy kod przyśpieszy.**
   Po optymalizacji transakcja DELETE kończyła się przed `kill` i test „przechodził"
   przypadkiem. Tryb `crash` musi być w programie (`delcrash`, `crash` w `ins_check`),
   nie w skrypcie.

---

## 2026-12-20 — etap 5.4: SQL z prawem zapisu (`INSERT`/`UPDATE`/`DELETE`, `BEGIN/COMMIT/ROLLBACK`)

Cel etapu: **z poziomu SQL-a** wykonać ten sam ciąg operacji w StrataSQL i w `sqlite3`
i dostać **tę samą bazę**. Do 5.3 silnik umiał zapisywać (drzewa, freelist, dziennik),
ale nie było wykonawcy DML-a ani powłoki — wszystko było wołane z programów kontrolnych.

### Co doszło

| element | rozwiązanie |
|---|---|
| `core/sqlsh.core` → `build/sqlsh` | `sqlsh <baza> <skrypt>`, instrukcja na linię, `#` = komentarz; to samo, co `sqlite3 baza < skrypt` |
| parser DML w `core/sql.core` | `INSERT INTO t (kolumny) VALUES (...)`, `INSERT INTO t VALUES (...)`, `UPDATE t SET a=…[,b=…] [WHERE …]`, `DELETE FROM t [WHERE …]`, `BEGIN`/`COMMIT`/`ROLLBACK` |
| `WHERE` | te same predykaty co czytnik: `kol = / <> / < / <= / > / >= / IS NULL / IS NOT NULL`, `AND`/`OR`, `LIKE`; po rowid i po `n` (indeks pokrywający) |
| wykonanie | kursor czytnika zbiera rowidy do partii, po każdej partii drzewo jest zapisywane, a kursor **przewijany od nowa** — dzięki temu `DELETE` i `UPDATE` widzą świeży stan drzewa |
| transakcje | `BEGIN` odracza `commit`, `ROLLBACK` odtwarza strony z dziennika `wr.core`, `COMMIT` pisze strony + nagłówek + uwalnia dziennik |
| kasowanie wpisów indeksu | `del_index_key` (klucz w liściu i klucz promowany w węźle), `del_promoted`, `unlink_empty` |

### Trzy błędy silnika, które wyszły dopiero na SQL-u

1. **`DELETE` gubił wpisy indeksu** (`row N missing from index`). Winne okazało się
   rozliczanie komórek przy usuwaniu: `a_fits` liczyło miejsce po `a_del`, a `a_del(ci)`
   na komórce *węzła indeksu* kasowało wskaźnik lewego dziecka (osierocone poddrzewo).
   Teraz `del_promoted` nie usuwa komórki, tylko podmienia klucz na następcę.
2. **Brak `bt.flush()` w `tx_auto_end`** — po `COMMIT` nowe strony żyły tylko w pamięci,
   więc `sqlite3` otwierał plik bez ostatnich zmian (i bez błędu).
3. **Klucz promowany wracał z węzła do liścia** — gdy `unlink_empty` zdejmował ostatnią
   komórkę węzła, w której siedział promowany klucz, `node_cell_pos` zwracało `-1`,
   a stary kod kończył `return 0`, gubiąc następcę. Poprawka: przy `ci < 0` klucz jest
   usuwany z liścia i wstawiany ponownie (`del_index_key` + `insert_at`).

Do tego dwa błędy *własnego* kodu pomocniczego (nie silnika):

4. **`parse_schema` nie zerowało `_schema_used`** — po ~113 instrukcjach DML każde
   `INSERT` kończyło się `nieznana kolumna` (offset nazw rósł o 10 B na instrukcję,
   aż wyszedł poza `buf _names[1024]`). Teraz licznik jest zerowany na starcie
   i pilnowany strażnikiem.
5. **`sqlsh` czytał skrypt tylko do 64 KiB** — skrypt z 5000 `INSERT`-ów ucinał się
   po **983 liniach** bez żadnego komunikatu (wynik: `count 200983` zamiast `205000`).
   Czytanie jest teraz strumieniowe: porcja → wszystkie pełne linie → resztę na początek.

### Odbiór (`make check-dml`, 27 kontroli)

| kontrola | wynik |
|---|---|
| `.dump` po scenariuszu DML | **bajt w bajt jak `sqlite3`** |
| kompletność `idx_n` | brakuje **0** wpisów |
| 200×INSERT / UPDATE / DELETE w transakcji, `ROLLBACK` | plik wraca **bajt w bajt** (`sha256`) |
| `integrity_check` po `COMMIT` | ok |
| 10 pasm × 3000 `UPDATE` | bez błędu, `integrity ok`, `sum(n)` **103077195** == `sqlite3` |
| stan po `INSERT 5000` / `DELETE 5000` / `UPDATE 1000` | `count` i `sum(n)` zgodne z `sqlite3`, `integrity ok` |
| `build/bench.db` | nietknięty (`sha256` przed/po) — testy jadą na kopiach |

Dodatkowo, poza `check-dml` (`UPDATE` 191 314 wierszy + `DELETE` 19 686):

```
nasze:   integrity_check=ok   179684 | 98047258
sqlite3:                       179684 | 98047258
```

### Czasy (best-of-3, `taskset -c 0`, vs `sqlite3` CLI na tych samych danych)

| operacja | StrataSQL | `sqlite3` | stosunek |
|---|---|---|---|
| INSERT 5000 | 236 ms (47 µs/wiersz) | 199 ms | **1,19×** |
| DELETE 5000 | 35 ms | 14 ms | **2,57×** |
| UPDATE 1000 (`cat` + `n`) | 34 ms | 9 ms | **3,81×** |
| UPDATE 191k + DELETE 20k | 7081 ms | 482 ms | **14,7×** |

Ostatni wiersz to znana słabość obecnej konstrukcji: każda partia wierszy wymaga
przewinięcia kursora od korzenia (`sync_reader` + ponowne szukanie), więc koszt
nie zależy od liczby zmienionych wierszy, tylko od liczby przejść po drzewie.
Do naprawy razem ze scalaniem stron w 5.5.

`page_count` po `INSERT 5000`: nasze **2150**, `sqlite3` 1894 — brak scalania
sąsiednich stron i niższe wypełnienie (5.5).

### Lekcje (5.4)

1. **Zgodność stanu trzeba mierzyć na SQL-u, nie na API.** Trzy błędy silnika (utrata
   wpisu indeksu, brak `flush`, klucz promowany) były niewidoczne dla testów wołających
   funkcje bezpośrednio — wyszły dopiero przy 200 tysiącach wierszy i porównaniu `.dump`.
2. **Błąd „nie znaleziono klucza" nie znaczy „klucz zniknął z drzewa"**. Trzeba było
   sondy porównującej stan *przed* każdym usunięciem, żeby wskazać wiersz 199715 jako
   moment zniknięcia — a i tak prawdziwą przyczyną był `node_cell_pos == -1`.
3. **Własne narzędzia też mają off-by-limit.** `buf _src[65536]` i licznik
   `_schema_used` dawały ciche, „prawie poprawne" wyniki (200983 zamiast 205000,
   błąd po 113 instrukcjach). Każdy bufor w ścieżce testu musi mieć jawny strażnik.
4. **Po automatycznej edycji `.core` liczyć nawiasy.** Brak jednego `loop … {`
   dał 703/704 nawiasów i crasującą binarkę bez komunikatu kompilatora
   (BUGS-STRATA #6, reproduktor `core/repro_braces.core`).

---

## Etap 5.4b — NULL w indeksie, REAL-i i przyczyna SIGSEGV-a (sesja po 5.4)

### 1. NULL — zrobione i sprawdzone

`WHERE kol IS NULL` / `IS NOT NULL` (op 6/7 w `parse_where`), `SET kol = NULL`,
NULL-e w kluczach indeksu (`n_null` w `bt.core`, `idx_cmp` z NULL-em mniejszym od
wszystkiego) i poprawka `row_n` (sentinel `-1` gubił się przy `__mem_ld8`; flaga
`_gn_ok` zamiast pętli).

Kontrola na 200 000 wierszy + 5 dopisanych z NULL-ami (`tools/check_dml.py`, sekcja 2b):

```
rc=0 | integrity_check = ok | .dump bajt w bajt jak sqlite3
count/sum(n): 200005 / 100204892   == sqlite3
wpisów w idx_n dla NULL-i: 2 (== sqlite3), porządek [None, None, -6] … [1000, 1000, 1000]
```

### 2. REAL — literały, wartości i wypis 15 cyfr (zrobione)

**(a) Gubienie cyfr literału — naprawione.** Parser składał ułamek jako
`i64(frac * 1e6)`, czyli **obcinał literał do 6 miejsc po kropce**:
`INSERT … 100.97812173478` zapisywało `100.978121`. To była utrata danych, nie
kosmetyka — wyszła na porównaniu `.dump`. Teraz w `_tv` jest cała liczba cyfr
literału, a w `_tl` liczba cyfr po kropce; wartość to `f64(dv) / 10^fdig` — jedno
dzielenie przez dokładną potęgę dziesiątki, czyli zaokrąglenie poprawne (do 18 cyfr).
Po naprawie `.dump` (liczony przez `sqlite3` na naszym pliku) jest bajt w bajt
identyczny ze wzorcem.

**(b) Wypis 15 cyfr znaczących — zrobiony.** `wf6` liczy cyfry dokładnie:
`x = m · 2^kk` (`m < 2^53`), potem `m` mnożone przez 2 (`kk > 0`) albo przez 5
z dzieleniem przez `10^|kk|` (`kk < 0`), na cyfrach dziesiętnych, w oknie 24 cyfr,
ze znacznikiem „sticky" dla cyfr obciętych. Zaokrąglenie na 15. cyfrze jest
poprawne (half-even), jak w `printf`/Pythonie. Wypis pokrywa `3.0`, `0.1`,
`100.97812173478`, `1.0e-05`, `2500.0`, `-42.125`, `1234567.875`, `0.0001`,
`1.79769313486232e+308`, `4.94065645841247e-324` — wszystkie jak w sqlite3.

**Dwie pułapki po drodze (obie moje, nie kompilatora):**

1. *Podwójny padding zer* — w gałęzi `E >= 0` zer wypisywała i pierwsza pętla
   (śmieci za obciętą mantysą), i druga (padding), więc `2500.0` wychodziło jako
   `250000.0`. Diagnozę utrudniło to, że sprawdzałem wartość **przez ten sam
   formatter** (`wf6(f64(2500))`) — patrz `docs/BUGS-STRATA.md` #9 (wycofane).
2. *Zaokrąglanie „jak sqlite3"* — próba udania sqlite3 przez dwa kroki
   (16 cyfr → 15) dała **9 931** różnic, bo dokładała zaokrąglenie tam, gdzie
   go nie ma. Zostało jedno poprawne zaokrąglenie na 15 cyfr.

**Czego nie dogoniliśmy — i świadomie.** `sqlite3` CLI wypisuje 199 996 z 200 000
wartości `bench.db` tak samo jak my. Pozostałe **4** to przypadki, w których to
sqlite3 odchodzi od poprawnego zaokrąglenia: jego `sqlite3FpDecode()` sprowadza
double do 17 cyfr przez przybliżone `sqlite3Fp2Convert10()` i zaokrągla w górę
wartość leżącą tuż pod połową, np. `609.3457550129325` (dokładnie
`609.3457550129324999943…`):

| | tekst |
|---|---|
| sqlite3 CLI | `609.345755012933` |
| `printf`/Python (poprawne 15 cyfr) | `609.345755012932` |
| nasz `sqlsh` | `609.345755012932` |

Dogonić to można tylko portem `Fp2Convert10` + tabel `powerOfTen` (26+26 wpisów,
mnożenie 160-bitowe) — czyli ~300 linii kodu odtwarzającego *mniej dokładny*
algorytm. Nie zrobiliśmy tego; zamiast tego `make check-real` liczy różnice na
całej kolumnie i **dopuszcza wyłącznie** te, w których nasz tekst równa się
poprawnemu zaokrągleniu (`"%.15g" % v`), więc cichy regres nie przejdzie:

```
200000 wierszy; różnic: 4 (z tego 4 to przypadki, w których to sqlite3 nie
zaokrągla poprawnie, 0 nieusprawiedliwionych)
```

Stan po naprawie (te same `INSERT`-y w naszym `sqlsh` i w `sqlite3`):

| wiersz | literał | nasz wypis | sqlite3 | `.dump` (z naszego pliku) |
|---|---|---|---|---|
| 500001 | `3.0` | `3.0` | `3.0` | identyczny |
| 500002 | `100.97812173478` | `100.97812173478` | `100.97812173478` | identyczny |
| 500003 | `0.00001` | `1.0e-05` | `1.0e-05` | identyczny |
| 500004 | `2500.0` | `2500.0` | `2500.0` | identyczny |

### 2a. Dlaczego nowe nazwy mają prefiksy `_w6_`

Formatter dostał własną pamięć roboczą (`buf _w6mem[512]`) i własny zestaw nazw
(`_w6fb`, `_w6oc`, `_w6_dgl`, `_w6_dgd`, `_w6_sticky`, `_w6_ol`, `_w6_mul2`,
`_w6_mul5`, `_w6_mm_one`, a lokalne `w6_*`). To nie kosmetyka: po BUG #8 (kolizje
nazw danych) każda nowa nazwa globalna w tym projekcie jest potencjalnym
najechaniem na pamięć innego modułu, a `make check-names` liczy takie kolizje
per binarka.

### 2b. Czytnik na pliku napisanym przez SQLite — cztery błędy (naprawione)

Do tej pory cały odbiór jechał na `build/bench.db`, gdzie `val` ma zawsze część
ułamkową. Test `make check-sqlite` (`tools/check_sqlite.py`) tworzy plik przez
`sqlite3`, wkłada wszystkie trudne klasy wartości i porównuje pełne wyniki.
Wyszły cztery błędy czytnika — wszystkie w wydruku/porządkowaniu, żaden nie
dotyczył zawartości pliku (sha256 po czytaniu bez zmian):

| błąd | objaw | naprawa |
|---|---|---|
| REAL zapisany jako liczba całkowita (**MEM_IntReal**) | `1.0` wypisywało się jako `1`, `2500.0` jako `2500` | `print_col`: gdy kolumna zadeklarowana `REAL`, a w rekordzie serial 1..9 → `wf6(col_f64)` |
| `ORDER BY` po kolumnie z mieszanymi typami | `1.0e-05, 0.25, 1.5, -2.0, 0.0, 1.0, 2.0, 3.0` zamiast rosnąco | `key_of`: dla kolumny `REAL` klucz liczbowy (`key_f64`), nie „surowa" liczba całkowita |
| `key_f64` odwracał znak | `ORDER BY val` dawał wszystkie ujemne na końcu | mapa monotoniczna **przy porównaniu ze znakiem**: ujemne → `(~bits)^2^63`, dodatnie → `bits` |
| `NULL` w `ORDER BY` | NULL-e lądowały w środku (`ASC`), a w `DESC` na początku | `key_of`: `t == 0` → klucz najmniejszy z możliwych |

Dlaczego to umykało: SQLite zapisuje `1.0` jako **liczbę całkowitą** (serial 9,
oszczędza 7 bajtów), a `typeof(val)` nadal mówi `real` — więc w plikach pisanych
przez SQLite ta sama kolumna ma w różnych wierszach różne typy w rekordzie.
Test wypisuje dowód, że tę ścieżkę naprawdę sprawdza:

```
serial type kolumny val: całkowite 6/15 wierszy, reszta 7 (8-bajtowy REAL)
```

Po naprawach: 9/9 klas zapytań identycznych z `sqlite3` (wartości, `ORDER BY`
ASC/DESC, agregaty, `WHERE` po REAL, NULL-e, całe wiersze), także dla `1e308`,
`5e-324`, `-0.0`, `1e15`.

**Znane ograniczenie:** kolumna o affinity innej niż `REAL`/`INTEGER` (np.
`NUMERIC`), w której SQLite trzyma część wartości jako całkowite, a część jako
REAL, może się źle porządkować — klucze całkowite i `f64` żyją w innych
przestrzeniach. W praktyce dotyczy to kolumn bez zadeklarowanego typu.

### 3. Prawdziwa przyczyna SIGSEGV-a w `./build/q` — BUG #8

Nie zmiany 5.4, tylko **kolizje nazw danych między modułami**: `buf _ht[917504]`
(hash grup w `sql.core`) i `var _ht[16384]i64` (cache stron w `bt.core`) to jeden
symbol, więc zapis do hash-mapy niszczył cache stron. Dlatego awaria zależała od
rozmiaru *niepowiązanych* globali (`buf _pad[1]` wywalał, `[128]` „leczył").

Naprawa: prefiksy modułowe (`_ght`, `_wob`, `_qsrc`, `_btf8`, `_dbf8`, `_scf8`,
`_scpun`) + strażnik `make check-names`. Reproduktor: `core/repro_collide.core`
(`1002000 / 0`, powinno być `1002000 / 1002000`). Po naprawie **żadna** sztuczna
„trucizna" globalna nie zmienia zachowania (`var _ag_err[16]f64`, `buf _pad[1]`,
`buf _pad[64]`, `var _zz[4]f64` → wszystkie `rc=0`, 19 bloków).

### 4. Stan baterii (po zmianach)

| cel | wynik |
|---|---|
| `make check` | **18 OK / 0 FAIL** |
| `make check-page` | 7/7 |
| `make check-tx` | 15/15 |
| `make check-ins` | 12/12 |
| `make check-del` | 15/15 |
| `make check-dml` | 27/27 + 12 kontroli REAL/NULL — wszystko OK |
| `make check-real` | 199 996/200 000 identycznych; 4 różnice = odchyłki sqlite3, 0 nieusprawiedliwionych |
| `make check-names` | 0 kolizji w żadnej binarce |
| `./build/q build/bench.db` | `rc=0`, 19 bloków |

### Lekcje (5.4b)

0. **Nie debuguj wartości przez funkcję, którą debugujesz.** `wf6(f64(2500))`
   pokazywało `250000`, bo `wf6` dublował zera — a ja szukałem błędu w kompilatorze
   (wycofany BUG #9). Wartość trzeba wypisać niezależnym kanałem.
1. **Kompilator, który nie ostrzega o duplikacie globala, kosztuje tydzień.**
   Objaw („SIGSEGV zależny od rozmiaru `buf _pad`") wyglądał jak błąd w świeżych
   zmianach; prawdziwą przyczyną była nazwa `_ht` w dwóch modułach.
2. **„Prawie poprawny" wydruk maskuje utratę danych.** 6 miejsc po kropce w parserze
   literału nie rzucało się w oczy przy `val` z `bench.db` (tam 6 cyfr wystarczało);
   wyszło na `.dump` z `100.97812173478`.
3. **Zanim uzna się nowy kod za winny, sprawdzić stałe.** `f64(2500) == 250000`
   w jednym module i `f64(2500) == 2500` w drugim to nie błąd mojej arytmetyki,
   tylko kompilacji (BUG #9) — trzy godziny na debugowanie ``wf6``-a było stratą.

## Etap 5.4d — BUG #2 i BUG #8 naprawione w kompilatorze, mniej fragmentacji przy `UPDATE`

Sesja poświęcona dwóm błędom **kompilatora STRATA**, które blokowały „golfowy”
zapis pętli w `core/*.core`, oraz wydajności masowych `UPDATE`.

### 1. BUG #2 — wywołanie w warunku pętli kasowało zmienną licznika

`loop db.idx_next() == 1 { n = n + 1 }` dawało `4` zamiast `10`: licznik zamarzał
po pierwszej iteracji. Winna nie była ani pętla, ani `next()` (oba iterowały
poprawnie), a **promocja lokalnej do rejestru**: `loop_reg_enter` nie wiedział,
że warunek pętli zawiera wywołanie funkcji, i rejestr z licznikiem nie był
odświeżany. Naprawa w `compiler/src/36_loop_opt.core`: `loop_reg_enter` skanuje
także **warunek** (`start_tok..end_tok`) i dla wywołań nie-inline oraz
`match/buf/table/print/fmt/os`/slicevar wyłącza promocję.

Reproduktory (`/tmp/f2`, w repo `core/repro_loop_reg.core`) dają teraz `10` /
`30` / `100` (było `4`). Po naprawie **usunięto obejście `_probe_n`** w
`core/sql.core` (`plan_probe` / `plan_probe_rev` liczą znowu lokalną `n`
w pętli z wywołaniem w warunku) — cała bateria zielona.

### 2. BUG #8 — dwie dane modułowe o tej samej nazwie

`var` i `buf` dzielą jedną przestrzeń nazw modułu, ale kompilator milczał przy
duplikacie — a przy linkowaniu jedna globalna zjadała drugą (to była prawdziwa
przyczyna SIGSEGV-a z 5.4b: `buf _ht[917504]` i `var _ht[16384]`). Teraz duplikat
to błąd `E2010 duplicate module-level data name` (`parse_var_decl`,
`parse_buf_decl`). Reproduktor `core/repro_collide.core` jest odrzucany z `E2010`.

Kolizja była też **w samym toolchainie**: `tools/strata_dev.core` i
`tools/strata_cli.core` miały `buf _st_digits[24]` → przemianowane na
`_dv_st_digits`. `compiler/src` (177 nazw) i `std` (398) po naprawie: 0 duplikatów.

Regresje: `tools/check_repro.py` (BUG #2 OK, BUG #8 OK, BUG #6 znany) wpięty
w `make repro`.

### 3. `UPDATE` — nadpisanie komórki w miejscu (mniej fragmentacji)

Każdy `UPDATE` robił `del_table` + `insert_at`, czyli dwa zejścia po drzewie i
przeniesienie komórki na inny koniec strony. Po 20 000 `UPDATE`-ów plik puchł
o 209 stron. Nowe `bt.in_place_row()` nadpisuje komórkę **bezpośrednio**, gdy
nowy rekord ma dokładnie tę samą długość (typowe `n = n + 1`, dopóki nie zmienia
się szerokość varintu); inaczej leci dotychczasowa ścieżka usuń+wstaw.

Ważny szczegół: komórkę trzeba zbudować **ponownie po** `del_table`, bo ta
funkcja używa tych samych buforów roboczych i nadpisywała gotowy rekord —
objawem było `Rowid out of order` i `database disk image is malformed`
(przy 191 tys. wierszy, przy 20 tys. jeszcze nie).

| operacja (bench.db, 200 000 wierszy) | przed | po | sqlite3 |
|---|---|---|---|
| UPDATE 191k + DELETE 20k: czas | 7,40 s | **6,83 s** | 0,50 s |
| UPDATE 191k + DELETE 20k: `page_count` | 3433 | **2225** | 1866 |
| UPDATE 20k: `page_count` | 2058 | **1935** | 1849 |
| DELETE 20k: `page_count` | — | **1847** | 1847 |

`integrity_check ok`, stan końcowy identyczny z sqlite3 (`180000|90337393`).

### 4. Gdzie realnie ucieka czas przy `UPDATE` (pomiar, nie domysł)

| wariant | czas | na wiersz |
|---|---|---|
| sam skan 195k wierszy (`SELECT count(*)`) | 0,017 s | 0,09 µs |
| `UPDATE t SET cat='x'` 195k (klucz indeksu bez zmian) | 1,88 s | 9,6 µs |
| `UPDATE t SET n=n+1` 195k (klucz indeksu się zmienia) | 6,83 s | 35,0 µs |
| sqlite3, to samo | 0,50 s | 2,6 µs |

Czyli **75 % czasu to utrzymanie indeksu** (`del_index` + `insert_at` na
`idx_n`, ~26 µs na wiersz), a nie skan ani zapis wiersza. Sprawdzone i
wycofane: scalanie usuń+wstaw klucza indeksu w jednym zejściu
(`replace_index_key`) nie dało mierzalnej poprawy (6,99 s vs 6,83 s) — wąskie
gardło jest niżej, w samym `del_index`/`ins_rec` (podziały i separatory),
więc temat wchodzi w etap 5.5 razem ze scalaniem stron.

### 5. Stan baterii (po zmianach)

| cel | wynik |
|---|---|
| `make check` | 18 OK / 0 FAIL |
| `make check-page` / `check-tx` / `check-ins` / `check-del` | 7/7, 15/15, 12/12, 15/15 |
| `make check-dml` / `check-real` / `check-sqlite` / `check-names` | OK / OK / OK / 0 kolizji |
| `make repro` | zielony (BUG #2, BUG #8, BUG #6 znany, f64, kursor indeksu 200 000/200 000) |
| `./build/q build/bench.db` | `rc=0`, 19 bloków |

`build/bench.db` nietknięty (`sha256 ad4ce9a5e323…`); wszystkie pomiary na kopiach.

### Lekcje (5.4d)

0. **Bug w kompilatorze wygląda jak bug w Twoim kodzie.** `4` zamiast `10`
   wyglądało na zepsutą pętlę; pętla była dobra — kompilator nie zauważał
   wywołania w *warunku* (a nie w ciele).
1. **Brak błędu przy duplikacie nazwy to bomba z opóźnionym zapłonem.** Ten sam
   mechanizm (wspólna przestrzeń nazw `var`/`buf`) raz dał SIGSEGV zależny od
   rozmiaru `buf _pad`, a raz cichą kolizję w toolchainie.
2. **Optymalizacja zapisu bez `integrity_check` to zgadywanka.** Nadpisanie
   komórki w miejscu „działało” na 20 000 wierszy i sypało się na 191 000 —
   dopiero `pragma integrity_check` po każdej zmianie pokazał skalę.
3. **Mierzyć, zanim się optymalizuje.** Skan 195k wierszy to 0,017 s, więc cały
   czas siedzi w indeksie; bez tego pomiaru „optymalizowałbym” skan.

## Etap 5.5a — koszt `UPDATE`: klucze promowane w węzłach indeksu (2× szybciej)

Po 5.4d został zmierzony fakt: przy `UPDATE t SET n = n + 1` (195 tys. wierszy)
**75 % czasu to utrzymanie indeksu**. Ten etap go rozbraja.

### 1. Jak zmierzono (bez zegara i bez profilera)

W `std` nie ma `clock_gettime`, nie ma `perf` ani `strace`, więc zamiast czasu
policzono **pracę**: do `bt.core` weszły (chwilowo) liczniki `pgptr`, braków
w cache stron, `split_here`, `a_load` (rozpakowanie strony do bufora roboczego)
i `a_write` (zapis kanoniczny). Wynik dla 195 tys. `UPDATE`-ów:

| licznik | przed | po |
|---|---|---|
| `pgptr` (dotknięcia stron) | 4 268 532 | — |
| `a_load` (rozpakowanie strony) | **167 873** | **1 217** |
| `a_write` (przebudowa i zapis strony) | **84 542** | **1 214** |
| `split_here` | 380 | 380 |

`page-`/`miss` w cache: 2194 — cała baza mieści się w buforze, więc to nie I/O.

### 2. Co się działo: klucz promowany „idzie za skanem"

`del_index` szuka klucza w liściu; jeśli go tam nie ma, klucz jest **promowany**
do węzła (tak wygląda drzewo indeksu: komórki stron 0x02 to pełne wpisy, nie kopie
separatorów). Wtedy `del_promoted` podmienia klucz w węźle na jego następnik —
czyli **usuwa następnik z liścia i wkłada go do węzła**. Dotychczas robiło to
`a_load` + `a_del`/`a_ins` + `a_write`, czyli pełne rozpakowanie i zapis strony
węzła (~200 kluczy), dwa razy na wiersz.

Sztuka polega na tym, że to nie jest ścieżka „rzadka". `UPDATE ... WHERE id > N`
idzie po indeksie, więc **następnikiem usuwanego klucza jest klucz, który za
chwilę sam usuniemy** — promocja wędruje razem ze skanem. Zmierzone: 83 328 z
195 000 `UPDATE`-ów (43 %) trafiało w tę drogę.

Sprawdzone niezależnie (własny spacer po B-drzewie w Pythonie): w `bench.db` jest
575 kluczy w węzłach + 199 425 w liściach = 200 000 wpisów, a po 50 tys.
`UPDATE`-ów jest ich 716 — czyli promocja rzeczywiście przenosi się z klucza na
klucz, zamiast być stałym zbiorem.

### 3. Naprawa

`bt.node_key_swap()` — podmiana klucza promowanego **na miejscu**: pozycja klucza
w węźle czytana wprost ze strony (`node_key_raw`, bisekcja po surowych bajtach,
bez `a_load`), `delete_in_place` + `insert_in_place` na stronie węzła, z kontrolą
miejsca *przed* usunięciem (gdy następnik się nie mieści — dotychczasowa wolna
ścieżka z przebudową). Trzeci stan (`2` = usunięte, nie wstawione) jest
obsłużony i kończy się przebudową, ale w praktyce nie występuje.

Druga zmiana: `idx_cmp_sk()` — klucz bieżącego wyszukiwania dekodowany **raz na
binsekcję** (`idx_setkey`) zamiast raz na porównanie w `idx_cmp`. Bisekcja robi
~8 porównań, więc to połowa dekodowań mniej w `inode_child_raw`, `ileaf_pos_raw`,
`idx_leaf_find` i `node_key_raw`.

### 4. Wynik

| operacja (bench.db, 200 tys. wierszy) | 5.4d | 5.5a | sqlite3 |
|---|---|---|---|
| `UPDATE 191k + DELETE 20k` | 6,83 s | **3,67 s** | 0,56 s |
| — krotność | 13,7× | **6,6×** | — |
| `UPDATE 20k` | 0,41 s | **0,33 s** | 0,05 s |
| `page_count` | 2225 | 2225 | 1866 |
| `integrity_check` | ok | ok | — |
| stan końcowy (`count/sum(n)`) | `180000/90337393` | `180000/90337393` | to samo |

Skład kosztu po zmianach (195 tys. wierszy): `UPDATE t SET n = n + 0` (klucz
indeksu bez zmian) 1,23 s, `n = n + 1` 3,67 s — czyli indeks to nadal ~12 µs na
wiersz (zejścia po drzewie), ale nie 26 µs.

### 5. Baterie

`check` 18/0, `check-page` 7/7, `check-tx` 15/15, `check-ins` 12/12,
`check-del` 15/15, `check-dml` OK, `check-real` OK, `check-sqlite` OK,
`check-names` 0 kolizji, `make repro` zielony. `bench.db` nietknięty.

### Lekcje (5.5a)

0. **Bez zegara licz pracę, nie czas.** Liczniki `a_load`/`a_write` pokazały
   w jednym przebiegu to, czego nie pokazałby żaden pomiar czasu: 167 tys.
   rozpakowań stron węzłów.
1. **Ścieżka „rzadka" bywa gorąca.** Klucze promowane to 0,3 % wpisów, ale
   trafiało w nie 43 % usunięć — bo skan po indeksie idzie dokładnie po
   następnikach promowanych kluczy.
2. **Sprawdzić strukturę niezależnym narzędziem.** Spacer po stronach w Pythonie
   (575 kluczy w węzłach + 199 425 w liściach = 200 000) rozstrzygnął spór
   „to drzewo jest zepsute" vs „tak właśnie działa indeks SQLite".

## Etap 5.5b — masowe `DELETE` nie gubi już danych (BUG #10)

Przy okazji pomiarów wyszedł błąd z etapu 5.3, wcześniej niezauważony, bo testy
`check-del` kasują po kilka tysięcy wierszy:

```
$ sqlsh bench.db            # 200 000 wierszy
DELETE FROM t WHERE id > 100000
ERR DELETE: bt.delete_row = -1     → cała instrukcja wycofana, 0 usuniętych
```

Instrukcja `DELETE` idzie porcjami po `BATCH = 65536` wierszy. Przy dwóch
porcjach stan bazy psuł się tak, że kolejne wyszukiwanie wiersza (po rowid)
trafiało w zły liść — a przy `DELETE FROM t WHERE id > 0` ginęły całe poddrzewa.

### Przyczyna (jedna, z trzema objawami)

`unlink_empty()` odlinkowywał pusty liść z rodzica, ale gdy **rodzic tracił
ostatnią komórkę**, jego jedyne pozostałe dziecko (`_arm`) zostawało
**osierocone**: drzewo nadal wskazywało zwolnioną stronę, a poddrzewo pod `_arm`
przestawało być osiągalne. Dodatkowo:

- gdy korzeń opustoszał, strona korzenia była zwalniana — a jej numer trzyma
  schemat w stronie 1;
- klucz węzła w drzewie TABELI to największy rowid poddrzewa; po utracie
  skrajnie prawej komórki dziadek dalej trzymał starą wartość (wyszukiwanie
  wysokich rowidów schodziło w zły liść).

### Naprawa (`core/bt.core`)

1. **Podmiana zamiast osierocenia**: gdy węzeł się opróżnia, jego dziecko
   `_arm` wchodzi w miejsce odlinkowanego (podmiana wskaźnika w dziadku).
2. **Zwinięcie korzenia**: gdy korzeń opustoszeje, treść jego jedynego dziecka
   jest kopiowana do strony korzenia (numer strony zostaje), a dziecko
   zwalniane.
3. **Korzeń nigdy nie trafia do freelisty**: `del_leaf_cell`/`del_leaf_idx`
   dostają numer korzenia i ostatnia komórka w korzeniu zostawia go jako
   pusty liść.
4. **Naprawa separatorów w górę** po utracie skrajnie prawej komórki
   (tylko drzewo tabeli — w indeksie klucze węzłów to prawdziwe wpisy).
5. **Bez duplikatu wpisu**: przy podmianie wskaźnika komórka z kluczem ZOSTAJE,
   więc jej klucza nie odkładamy do ponownego wstawienia (wcześniejsza wersja
   zostawiała w indeksie jeden wpis-duplikat — `wrong # of entries in index`).

### Nowa bateria: `make check-mass`

| przypadek | wynik |
|---|---|
| `DELETE id > 100000` (2 porcje, 100 tys. wierszy) | stan == sqlite3, `integrity ok`, wpisy w indeksie == wiersze |
| `DELETE id < 165537` (3 porcje, 165 tys.) | jak wyżej |
| `DELETE id > 0` (wszystko) | 0 wierszy, 0 wpisów w indeksie, `integrity ok` |
| `UPDATE 191 tys. + DELETE 20 tys.` | `180000/90337393`, jak w sqlite3 |

### Drobne (koniec kolejki 5.5)

- `sqlsh` mówi teraz **co** jest nie tak przy otwarciu bazy do zapisu:
  „brak tabeli `t` w schemacie — zrob `make db`", „brak indeksu `idx_n`",
  „to nie jest baza SQLite" (wcześniej tylko liczba ujemna).
- `tools/check.py` czyta wyjście binarek z `errors="replace"` — bajt nie-UTF-8
  nie wywala już porównania.

### Pomiar po zmianach (best-of-2, kopie `bench.db`)

| operacja (200 tys. wierszy) | nasze | sqlite3 | krotność | `page_count` |
|---|---|---|---|---|
| `UPDATE 191k + DELETE 20k` | 3,82 s | 0,49 s | 7,8× | 2225 / 1866 |
| `UPDATE n=n+1` 20k | 0,31 s | 0,04 s | 7,0× | 1935 / 1849 |
| `DELETE 100k` | 0,79 s | 0,14 s | 5,7× | **1847 / 1847** |
| `DELETE wszystko` | 1,69 s | 0,22 s | 7,5× | **1847 / 1847** |

Po `DELETE` liczba stron jest już identyczna jak w sqlite3 (puste liście wracają
do freelisty). Po masowych `UPDATE` zostaje 2225 vs 1866 — to nie scalanie
pustych stron, a **podział liści indeksu bez późniejszego wyrównania**
(dwa liście po ~50 % nie zmieszczą się w jednej stronie). Temat na 5.6
(balansowanie jak `balance_nonroot`: rozlewanie do sąsiadów przy wstawianiu).

### Lekcje (5.5b)

0. **Test, który nie przekracza progu, nic nie testuje.** Wszystkie baterie
   kasowały po kilka tysięcy wierszy; `BATCH` to 65 536, więc ścieżka
   wieloporcjowa nie była dotykana od etapu 5.3.
1. **„Odlinkowanie" pustej strony musi objąć całą ścieżkę.** Osierocone
   poddrzewo nie krzyczy: `integrity_check` przechodzi, dopóki nie sprawdzisz
   liczby wierszy.
2. **`integrity_check` to nie wszystko.** Błąd „wrong # of entries in index"
   wyszedł dopiero na `sqlite3`, bo nasz własny test porównywał tylko tabelę.

---

## Etap 5.6 — balansowanie liści indeksu (rozlanie do prawego sąsiada)

Cel: po masowych `UPDATE` (każdy `UPDATE` zmienia długość komórki, więc strona
pęka) i `DELETE` liczba stron nie powinna rosnąć o ~20 % względem `sqlite3`.

**Co zrobiłem:** gdy liść indeksu nie ma miejsca i nie jest korzeniem, `ins_rec`
próbuje *rozlać* go do prawego sąsiada (`spill_idx_right`) zamiast od razu dzielić:
oba liście plus separator z rodzica są budowane od zera budowniczymi `A`/`B`,
dzielone w połowie, zapisywane, a jeden wpis wraca do rodzica jako nowy separator.

### Zasadnicze odkrycie: w drzewie INDEKSU węzły też trzymają wpisy

`sqlite3` trzyma w drzewie indeksu wpisy **także w węzłach**: komórka węzła jest
pełnoprawnym wpisem indeksu (a nie kopią „maksimum dziecka"). Sprawdzone na
`bench.db`:

| co | ile |
|---|---|
| wpisów w liściach | 199 425 |
| wpisów w węzłach | 575 |
| razem | 200 000 = liczba wierszy, wszystkie unikalne |

Wniosek: rozlanie liścia to **obrót** (rotacja) przez separator — separator
schodzi do liścia, inny wpis idzie do rodzica. Wersje, które „promowały maksimum
dziecka" (kopiując wpis z liścia), dublowały jeden wpis i gubiły drugi:
`integrity_check` mówił wtedy `row N missing from index idx_n`, choć liczba wpisów
w drzewie schodziła się co do jednego.

### Trzy pułapki, które zjadły najwięcej czasu

1. **`cell_len(p, 5)` to nie komórka węzła indeksu.** Komórka węzła indeksu to
   `[4 B dziecko][varint długość][payload]` (typ 2), a `cell_len(p, 5)` liczy
   `[4 B][varint klucz]` (typ 5, węzeł *tabeli*) — o kilka bajtów za krótko.
   Skutek: obcięty separator i komórki nachodzące na siebie o 1 bajt
   (`Multiple uses for byte ... of page`). Trzeba `cell_len(p, typ_strony)`.
2. **Separator nie trafia „za nowy wpis", tylko na koniec wpisów liścia.**
   Nowy klucz może wylądować w środku liścia, ale separator jest większy od
   *wszystkich* kluczy lewego dziecka. Wstawienie go pod `pos + 1` psuło
   kolejność w liściu w losowych miejscach (dokładnie te „6 inwersji", które
   wcześniej zwalałem na `insert_in_place`).
3. **Strony ruszane w miejscu muszą być „czyste"** (`page_clean`) — stary
   wniosek z 5.5, ale tu wrócił: nowa wersja i tak buduje strony od zera,
   więc problem zniknął z definicji.

### Wynik (best-of-3, kopie `bench.db`, `sha256 = ad4ce9a5e3235c1f`)

| operacja (200 tys. wierszy) | nasze | `sqlite3` | `page_count` nasze / sqlite |
|---|---|---|---|
| `UPDATE n=n+1` po `id>5000`, potem `DELETE id>180000` | 3,13 s | 0,51 s | **1918 / 1866** |
| `INSERT 5000` (losowe `n`) | 0,20 s | 0,20 s | 1924 / 1891 |
| `UPDATE n = n + 1` 20k | 0,28 s | 0,05 s | **1868 / 1849** |

Przed 5.6 było 3,82 s i **2225** stron — czyli czas −18 %, stron −307
(13,8 % mniej). Do `sqlite3` brakuje 52 stron (2,8 %); resztę różnicy robi
scalanie liści przy `DELETE`, które mierzyłem wcześniej i odrzuciłem jako
nieopłacalne (1907 stron, ale 4,97 s vs 3,67 s — wpis wyżej w tym pliku).

### Bateria

`check`, `check-page`, `check-tx`, `check-ins`, `check-del`, `check-dml`,
`check-real`, `check-sqlite`, `check-names`, `check-mass`, `repro` — **11/11 OK**,
`integrity_check` = ok, liczba wpisów w indeksie == liczba wierszy
(także po 4× 5000 insertów i mieszance `UPDATE`/`DELETE`/`INSERT`).

### Lekcje (5.6)

0. **Format pliku trzeba sprawdzić, nie zgadnąć.** Trzy podejścia padły, bo
   zakładałem, że klucz węzła indeksu jest kopią klucza dziecka. Jeden skrypt
   w Pythonie (200 tys. wpisów, 575 w węzłach) zamknął temat w 10 minut.
1. **Zwalony test nie zawsze wskazuje winowajcę.** „Inwersje w liściu" wyglądały
   na błąd `insert_in_place`; naprawdę był to separator wstawiony w złe miejsce.
2. **Każdy `return 0` w nowej ścieżce to zapas bezpieczeństwa.** `spill` najpierw
   *sprawdza* (czy obie strony się zmieszczą, czy rodzic się zmieści), a dopiero
   potem pisze — dzięki temu nieudana próba nie zostawia śmieci i zawsze można
   wrócić do zwykłego podziału.

---

## Etap 5.7 — jawne odmowy (czego zapis nie utrzyma, tego nie ruszamy)

Zapis w StrataSQL jest wyspecjalizowany: **tabela `t` (id, cat, val, n) i jeden
indeks `idx_n(n)`**. Do tej pory baza o innym kształcie otwierała się „prawie":
np. tabela z kolumną `UNIQUE` ma dodatkowe drzewo (indeks `sqlite_autoindex_t_1`),
którego nasz `INSERT` nie uzupełnia. Nasz zapis przechodzi, `sqlite3` widzi bazę
rozjechaną, a `integrity_check` mówi `wrong # of entries in index`. To najgorszy
możliwy tryb awarii — cicha korupcja cudzego pliku.

Dlatego przy otwarciu **do zapisu** (`sql.open_rw`) działa teraz `bt.guard_schema()`:
skanuje `sqlite_master` i definicje w nim zapisane i **odmawia z konkretnym
komunikatem**, zanim cokolwiek zostanie zapisane:

| wykryte | komunikat |
|---|---|
| tryb WAL (bajty 18/19 nagłówka = 2) | „baza w trybie WAL — zapisujemy tylko z dziennikiem rollback" |
| `WITHOUT ROWID` | „tabela `t` jest WITHOUT ROWID — nie obslugujemy" |
| dodatkowy indeks (w tym `sqlite_autoindex_*` od `UNIQUE`) | „tabela `t` ma dodatkowy indeks — nie utrzymamy go" |
| trigger | „tabela `t` ma trigger — nie utrzymamy go" |
| `CHECK` | „tabela `t` ma ograniczenie CHECK — nie sprawdzimy go" |
| `FOREIGN KEY` / `REFERENCES` | „tabela `t` ma klucz obcy — nie sprawdzimy go" |
| `COLLATE` | „kolumna z COLLATE — nie odtworzymy porzadku sortowania" |
| `AUTOINCREMENT` | „AUTOINCREMENT — nie utrzymamy tabeli sqlite_sequence" |
| `UNIQUE` w definicji tabeli | „UNIQUE w definicji tabeli — nie utrzymamy indeksu unikalnosci" |
| `idx_n` wielokolumnowy | „indeks `idx_n` jest wielokolumnowy — nie utrzymamy go" |

Test: **`make check-refuse`** — 11/11 (`tools/check_refuse.py` buduje po jednej
bazie sqlite3 na każdy przypadek, plus kontrolę negatywną: zwykła baza `t` + `idx_n`
musi zostać przyjęta). Kody błędów to `-21..-30`, czyli `-20 + kod guardu`.

### Po drodze: typy serial w rekordzie to varinty

Kontrola czyta definicje tabeli z `sqlite_master`, więc rozbiera rekord ręcznie.
Pierwsza wersja brała typ serial **jednym bajtem**. Tekst od 51 znaków ma typ
`129..255` zapisany na dwóch bajtach (`0x81 0x27` = 167), więc długość wychodziła
58 zamiast 77 — `CREATE TABLE` ucinał się w połowie i `UNIQUE`/`CHECK`/`WITHOUT`
przechodziły niezauważone. Poprawnie: `vlen/rdv` (varint), tak jak wszędzie indziej.

### Bateria po 5.7

`check`, `check-page`, `check-tx`, `check-ins`, `check-del`, `check-dml`,
`check-real`, `check-sqlite`, `check-names`, `check-mass`, `repro`,
**`check-refuse`** — 12/12 OK, `bench.db` bez zmian (`sha256 ad4ce9a5…`).

### Lekcje (5.7)

0. **Odmowa jest funkcją, nie porażką.** Baza, której nie utrzymamy, musi być
   odrzucona *przed* pierwszym zapisem — inaczej psujemy plik użytkownika,
   a on dowiaduje się o tym z `integrity_check`.
1. **Sprawdzać na prawdziwych plikach sqlite3.** Wszystkie 10 odmów to bazy
   zbudowane `sqlite3` w `tools/check_refuse.py` — żadna nie jest „na niby".

---

## Etap 5.8 — scalanie liści: wynik negatywny, dwie naprawy po drodze

### 1. Scalanie liści przy `DELETE` — sprawdzone, nie pomaga

Zaimplementowałem `merge_idx_leaf`: gdy liść indeksu po `DELETE` zrobi się
pusty (zajęte < 1/3 strony), liść + separator z rodzica + prawy sąsiad są
scalane na **jedną** stronę, komórka-separator znika z rodzica, a stary liść
wraca do freelisty (klucz schodzi do liścia, więc liczba wpisów się nie zmienia).

Pomiar (**best-of-2**, kopie `bench.db`):

| operacja | bez scalania | ze scalaniem | `sqlite3` |
|---|---|---|---|
| `DELETE id > 100000` (100 tys.) | 660 ms, **1847 stron** | 636 ms, **1847 stron** | 137 ms, 1847 stron |
| `UPDATE 195k + DELETE 20k` | 3,13 s, 1918 stron | 3,13 s, 1918 stron | 0,51 s, 1866 stron |

Czyli **zero różnicy w liczbie stron**: próg „liść < 1/3" w tych obciążeniach
praktycznie nie jest osiągany (po `DELETE` 100 tys. stron mamy dokładnie tyle
samo, co `sqlite3` — 1847). Reszta różnicy (1918 vs 1866 po `UPDATE`+`DELETE`)
siedzi po stronie **wstawiania**: `sqlite3` robi `balance_nonroot` (przekłada
wpisy między trzech sąsiadów przy każdym przepełnieniu), a my dzielimy stronę
na pół. Kod scalania **wycofałem** — nie zostawiam w drzewie ścieżki, która się
nie uruchamia. Wniosek do ewentualnego dalszego ciągu: żeby dojść do 1866,
trzeba trójstronnego balansowania przy `INSERT`, nie scalania przy `DELETE`.

Uwaga z tej próby (zapisana, bo kosztowała pół godziny): scalić **nie wolno**
w środku `del_promoted` — podmiana klucza promowanego w węźle zakłada, że
poddrzewo i strona węzła nie zmieniają się pod nogami. Objaw bez tej blokady:
`bt.update_row = -4`, 20 000 wierszy bez `UPDATE`, a `integrity_check` mówi „ok"
(sumy się nie zgadzają — i to jest jedyny sygnał).

### 2. `!=` — brakowało operatora w tokenizerze

`SELECT ... WHERE id != 5` kończyło się `ERR parser 8`: tokenizer znał `<>`,
`<=`, `>=`, `<`, `>`, ale nie `!`. SQLite traktuje `!=` i `<>` identycznie, więc
`!` + `=` mapuje teraz na ten sam kod co `<>`. **23/23 zapytań** w `make check`.

### 3. CICHY BŁĄD: `ORDER BY id DESC` / `ORDER BY rowid DESC` zwracał rosnąco

Wyszedł przypadkiem, przy dobieraniu zapytania testowego dla `!=`:

```sql
SELECT id FROM t ORDER BY id DESC LIMIT 4;
```

zwracało `1 2 3 4` zamiast `200000 199999 199998 199997` — **bez żadnego
komunikatu**. Przyczyna: `_ob_col == -1` (ORDER BY rowid/`id`) wyłączał
sortowanie, bo „skan tabeli i tak idzie po rowid" — ale kierunek `DESC` nie był
nigdzie realizowany. Teraz `ORDER BY rowid DESC` idzie przez sortowanie z
kluczem = rowid (top-N z `LIMIT`). Poprawne: z `LIMIT`, bez `LIMIT`, z `WHERE`
po indeksie i po kolumnie — 5 nowych zapytań w `make check`.

Lekcja: `check` porównywał 18 zapytań, w których **żadne** nie miało
`ORDER BY rowid DESC` ani `!=`. Zestaw testowy trzeba rozszerzać o przypadki
„brzegowe", bo cichy błąd w zapytaniu jest gorszy niż brak funkcji.

### Bateria po 5.8

`check` (**23/23 zapytania**), `check-page`, `check-tx`, `check-ins`, `check-del`,
`check-dml`, `check-real`, `check-sqlite`, `check-names`, `check-mass`, `repro`,
`check-refuse` — **12/12 kontroli OK**, `bench.db` bez zmian
(`sha256 ad4ce9a5…`).

---

## Etap 6 — overflow pages i długie rekordy (SQLite: „local payload" + łańcuch stron)

Cel: czytać wiersze większe niż strona. W SQLite payload rekordu dzieli się na
część lokalną (w komórce) i resztę w łańcuchu stron overflow — pierwsze 4 B
każdej takiej strony to numer następnej. Dziś czytnik brał tylko część lokalną
i „udawał", że to cały rekord.

### Co zrobione

- `db.core`: sklejanie łańcucha do bufora `_ofb[262144]` (256 kB) w `cur_next`,
  `rec_overflowed()`, `rec_too_big()`, wypis tekstu/BLOB bezpośrednio z pliku
  porcjami 4096 B (`col_bytes_raw`, `col_text_raw`, `col_is_blob`);
- `sql.core`: `print_cell` dla typu serial ≥ 12 pisze z pliku, a nie z 256-bajtowego
  bufora; sortowanie i `GROUP BY` obsługują wiersze z overflow (patrz błąd 5);
- `bt.core`/`pgtest.core`: ten sam wzór długości lokalnej payloadu.

### Błąd 1: zły dzielnik długości lokalnej → **segfault**

Wzór SQLite na lokalną porcję payloadu dzieli przez `usableSize-4` (całą stronę
pomniejszoną o 4 B nagłówka łańcucha), a nie przez „maximum lokalne - 4". Ze złym
dzielnikiem lokalna porcja wychodziła 958 B zamiast 923 B i **wskaźnik overflow
czytany był 3 bajty za daleko** — stamtąd numer „strony" będący śmieciem i
`SIGSEGV` (rc 139) na każdym pliku z długim wierszem.

### Błąd 2: typy serial czytane na dwóch bajtach

Nagłówek rekordu to varinty. Typ serial kolumny ≥ 8192 B (13 + 2·n ≥ 16384) jest
varintem **trzybajtowym**; czytanie go jako 2 bajtów rozjeżdżało cały nagłówek:
kolumna `n` wychodziła `9,6e+281`, a `val` w wierszu z 5 kB tekstu
`156842099844.518`. Teraz `decode_record` czyta typy `rd_varint`.

### Błąd 3: 256-bajtowy bufor wypisu ucinał tekst

`print_cell` składał wartość w `_nb[256]`, więc długi tekst kończył się na 255 B
(bez żadnego komunikatu). Dla serial ≥ 12 wartości idą teraz prosto z pliku
(`sys.write` porcjami 4096 B). Sprawdzone: 100 000 znaków → 100 001 B wyjścia,
BLOB 3000 B → 3001 B.

### Błąd 4: próg „kiedy payload się nie mieści" — zmierzony, nie zgadnięty

Pierwsza poprawka nadal dawała segfault, bo progiem było `usableSize-35`. Zmierzyłem
realne pliki sqlite3 (jedna komórka na stronę, payload czytany z komórki):

| payload P | zmierzone lokalnie | wniosek |
|---|---|---|
| 4004 | 4004 | próg = `usableSize-35` = 4061 (maxLeaf), nie 1002 |
| 4074 | 489 | wynik `minLeaf+(P-minLeaf)%(usable-4)` = 4074 > maxLeaf → **489**, nie 1002 |
| 4096 | 489 | to samo |
| 4204 | 489 | to samo |
| 5004 | 912 | `489+(5004-489)%4092` = 912 |
| 5019 | 927 | zgodne z populacją wiersza 5 kB |
| 9005 | 821 | |
| 20005 | 3637 | |
| 100005 | 1797 | 100 kB tekst |

Czyli: `P <= maxLeaf → P`, w przeciwnym razie
`n = minLeaf + (P - minLeaf) % (usable-4)`, a **gdy `n > maxLeaf`, lokalna porcja
spada do `minLeaf`** (nie przycina się do `maxLeaf`). Trzy warianty wzoru różnią
się tylko w tym ostatnim przypadku — i właśnie on wywalał czytnik.

### Błąd 5: sortowanie porównywało cudze bajty (cichy błąd)

Rekordy z overflow leżą w **jednym** wspólnym buforze `_ofb`, a sortownik trzymał
wskaźniki do rekordów — drugi taki wiersz nadpisywał pierwszy. Pierwszą wersją
była jawna odmowa (`ERR ORDER BY nieobslugiwany dla rekordow wiekszych niz strona`),
ale to odbierało poprawne zapytania typu `ORDER BY id DESC`. Poprawka:

- `db.pin_rec()` zwraca 0 dla wiersza z overflow — sortownik zapisuje wtedy **sam
  rowid**, a przy wypisie kursor wraca po ten wiersz (`use_pinned`);
- klucze **tekstowe** takich wierszy są kopiowane do areny `_srtk[4 MB]`
  (inaczej `ORDER BY cat DESC` zwracał wiersz 199 zamiast 303 — porównywał bajty
  ostatnio wczytanego rekordu). Gdy arena się skończy:
  `ERR za duzo tekstu z rekordow dluzszych niz strona do posortowania naraz`;
- remisy kluczy rozstrzyga teraz rowid rosnąco — kolejność przestała zależeć od
  układu kopca (i zgadza się z sqlite3, który w remisach też idzie po rowid).

### Błąd 6: długi literał w instrukcji → mylący komunikat

`INSERT ... VALUES ('…4090 B…')` kończyło się `ERR nieznana instrukcja`, bo tekst
instrukcji nie mieścił się w `_txt[4096]` i parser dostawał obcięty token.
Teraz: `ERR instrukcja nie miesci sie w buforze 4096 B — literaly tekstowe dluzsze
niz ~4000 B nieobslugiwane` (rc 31). Zapis nadal tworzy wyłącznie rekordy
mieszczące się w komórce strony (payload ≤ 4061 B), czyli **nigdy** nie potrzebuje
stron overflow — to jest świadome ograniczenie, nie przypadek.

### Test: `make check-overflow` (`tools/check_overflow.py`)

Buduje przez `sqlite3` bazę 305 wierszy: teksty 10 B … 100 kB, BLOB 3000 B,
payloady dokładnie na granicach typów (8191/8192 B). 14 kontroli, m.in.:

| zapytanie | wynik |
|---|---|
| `count(*), sum(n)`, `min/max(n)`, `count/min/max/sum WHERE id > 300` | zgodne z sqlite3 |
| `SELECT id, n WHERE n > 900` | zgodne (multizbiór) |
| `SELECT cat WHERE id = 301` (100 kB) / `id = 305` (BLOB) | pełna wartość |
| `SELECT id, cat WHERE id >= 299` | zgodne |
| `SELECT id FROM t ORDER BY id DESC LIMIT 5` | zgodne |
| `ORDER BY cat` / `ORDER BY cat DESC LIMIT 3` (bez BLOB-a) | zgodne, w tym remisy |
| `GROUP BY n` (262 grupy), `val, n WHERE n = 7` | zgodne |

### Znane ograniczenia po etapie 6 (uczciwie)

- **`BLOB` vs `TEXT` w `ORDER BY`**: nasz klucz sortowania traktuje BLOB jako
  najmniejszy, sqlite3 — jako największy (kolejność klas: NULL < liczba < TEXT < BLOB).
  Wiersze BLOB-owe są w teście wyłączone z porównania sortowania;
- **`LIMIT` przy `GROUP BY` jest ignorowany** (na `bench.db`, bez overflow:
  `GROUP BY cat LIMIT 3` → 90 wierszy), `HAVING` nie jest parsowany (`ERR parser`);
- **zapis** rekordów z overflow nieobsługiwany (jawna odmowa, patrz błąd 6);
- `pgtest.core` (sądownik zgodności stron) nadal nie skleja łańcucha overflow —
  pliki z długimi wierszami trzeba mu podawać bez nich; czytnik i `bt.core`
  mają już poprawiony wzór.

### Bateria po etapie 6

`check` (**23/23**), `check-page`, `check-tx`, `check-ins`, `check-del`, `check-dml`,
`check-real`, `check-sqlite`, `check-names`, `check-mass`, `repro`, `check-refuse`,
`check-overflow` (**14/14**) — **13/13 kontroli OK**, `bench.db` bez zmian
(`sha256 ad4ce9a5e3235c1f`).

---

## Etap 7 — brakujące funkcje czytnika: `DISTINCT`, `IN`, `LIKE`, `LIMIT/OFFSET`

Cztery funkcje, których brakowało w gramatyce, plus dwie poprawki, które wyszły przy
okazji (i bez których nowe funkcje liczyłyby bzdury).

### 7.1 `LIMIT n [OFFSET m]` i `LIMIT m, n` — także przy `GROUP BY`

`LIMIT` przy `GROUP BY` był **ignorowany** (na `bench.db`: `GROUP BY cat LIMIT 3`
zwracało 90 grup). Teraz `LIMIT`/`OFFSET` działają w każdej ścieżce: skan
strumieniowy, sortowanie (top-N powiększony o `OFFSET`), `GROUP BY` na tablicy
mieszającej i wariant sortujący, agregat bez `GROUP BY` (`LIMIT 0` → zero wierszy).

### 7.2 `DISTINCT`

Zbiór sygnatur wiersza (adresowanie otwarte, 262144 sloty × 16 B), a nie porównanie
z poprzednim wierszem — **pierwsza wersja była cicho błędna**: po posortowaniu po
kluczu `ORDER BY` równe wiersze nie muszą leżeć obok siebie
(`DISTINCT cat, n ... ORDER BY cat`: wiersze `cat1|999`, `cat1|1000`, `cat1|999`),
więc „porównaj z poprzednikiem" zostawiało duplikaty — 239 wierszy zamiast 165.
Sygnatura to dwa niezależne skróty 64-bit po typach i wartościach kolumn
(kolizja teoretyczna, praktycznie 2^-128); różnica typów `1` vs `1.0` daje różne
sygnatury, czego sqlite3 nie robi (tam to ta sama wartość).

`DISTINCT` **nie wymusza** sortowania — wynik idzie w kolejności `ORDER BY` albo
skanu, jak w sqlite3. Przy `DISTINCT` top-N wyłączamy: po scaleniu duplikatów może
zostać mniej niż `LIMIT` wierszy.

### 7.3 `IN (...)` / `NOT IN (...)`

Do 16 literałów (liczby całkowite, `REAL`, teksty), w `WHERE` razem z `AND`.
Lista jest sprawdzana w `row_matches`; `NULL` nie przechodzi (`IN` i `NOT IN`),
tak jak w SQL. Indeks nie jest używany (16 seeków bywa droższe niż skan) — świadomie.

### 7.4 `LIKE 'prefiks%'` / `NOT LIKE`

Obsługiwany wzorzec: `prefiks%` albo dokładny tekst. `_` i `%` w środku wzorca to
**jawna odmowa** z komunikatem, nie cicha bzdura:

```
ERR LIKE: obslugiwany tylko wzorzec 'prefiks%' albo dokladny tekst (bez _ i bez % w srodku)
```

Wielkość liter: ASCII bez rozróżnienia (`LIKE 'CAT1%'` trafia `cat1...`) — tak
zachowuje się `sqlite3` domyślnie. `BLOB` nie pasuje do `LIKE` (sqlite3 też nie).

### Poprawka A: teksty porównywane tylko do 256 bajtów

`text_cmp` kopiowało wartość kolumny do `_nb[256]`. Dla tekstów o wspólnym prefiksie
256 B `WHERE cat = '…'` wychodziło „równe" mimo różnej reszty. Teraz porównanie
idzie po **całej** wartości (`col_text_raw`), a test `check-overflow` ma literał
o wspólnym prefiksie 300 B.

### Poprawka B: kolejność klas wartości — `BLOB` > `TEXT`

Przy okazji testów `cat > 'k000…y'` wyszło 298 zamiast 299: wiersz z BLOB-em był
traktowany jak tekst i wypadał „mniejszy". W SQLite `BLOB` jest większy od każdego
`TEXT` — teraz `text_cmp` to respektuje, a `=`/`IN`/`LIKE` wymagają typu TEXT
(BLOB nie równa się literałowi tekstowemu).

### Poprawka C: skrót `GROUP BY`/`ORDER BY` z całej wartości

`key_of` haszował tylko pierwszy 512-bajtowy kawałek tekstu (przez `col_text`
z limitem), więc dwa teksty o wspólnym prefiksie ≥512 B trafiały do jednej grupy
`GROUP BY`. Teraz skrót liczy się z całej wartości.

### Testy

`make check` — **36/36 zapytań** (13 nowych: `OFFSET` w obu składniach, `DISTINCT`
jedno- i wielokolumnowy, `DISTINCT` z `ORDER BY ... DESC LIMIT`, `IN` na `n`/`id`/
`cat`, `LIKE` dodatni i `NOT LIKE`, `GROUP BY` z `LIMIT` i `LIMIT/OFFSET`).
`make check-overflow` — **21/21** (dopisane `LIKE`/`IN`/`DISTINCT` na rekordach
z overflow oraz trzy porównania tekstów >256 B).

### Czego nadal nie ma (kolejny krok)

- **`HAVING`** — `ERR parser`; filtr po agregatach wymaga własnych slotów na
  agregaty nieobecne w projekcji i dwóch ścieżek oceny (tablica mieszająca
  i wariant sortujący),
- **porządek `BLOB` vs `TEXT` w `ORDER BY`** — w porównaniach `WHERE` naprawiony,
  ale klucz sortowania nadal traktuje BLOB jak tekst (potrzebny klucz z klasą wartości),
- **`LIKE` z `_` / `%` w środku**, wielokolumnowe indeksy, szybszy sorter.

---

## Etap 8 — `HAVING`

Ostatnia brakująca konstrukcja z rodziny agregatów: filtr po **wynikach** agregatów,
a nie po wierszach (`HAVING` vs `WHERE`).

### Co zrobione

- gramatyka: `HAVING <agregat> {= != < <= > >=} <liczba> [AND ...]`, agregat to
  `count(*)`, `count(kol)`, `sum`, `min`, `max`, `avg`; pozycja między `GROUP BY`
  i `ORDER BY`,
- **agregat nieobecny w `SELECT`**: `SELECT cat FROM t GROUP BY cat HAVING count(*) > 2222`
  — parser dopisuje *ukryty* wpis w tablicy projekcji (`_pj_hide`), więc ta sama
  maszyneria agregatów go policzy, a wypis go pomija,
- ocena w **trzech** ścieżkach: tablica mieszająca (`hv_ok_hash` czyta wartości
  przy slocie grupy), wariant sortujący (`hv_ok_agg` czyta akumulatory) i agregat
  bez `GROUP BY` (jeden wiersz),
- `LIMIT`/`OFFSET` liczą się **po** odsianiu grup przez `HAVING` (grupy odrzucone
  nie zajmują miejsca w `LIMIT`),
- `NULL` (min/max/avg z pustej grupy) nie spełnia żadnego warunku — jak w SQL.

### Błąd złapany od razu: schemat czytany po parsowaniu

Pierwsza wersja rozwiązywała nazwy kolumn w `HAVING` już w parserze — a `db.load_schema()`
wołane jest dopiero w `exec_select`, więc `sum(n)` kończyło się
`ERR HAVING: oczekiwano …`. Teraz parser zapisuje tylko nazwę, a `hv_bind()`
rozwiązuje ją po wczytaniu schematu (tak samo jak `resolve_all` dla projekcji).

### Druga cicha bzdura: agregaty na kolumnie tekstowej

Przy testach wyszło, że `SELECT min(cat)` zwracało **0** (sqlite3: `cat0`) —
`sum/min/max/avg` liczą na `f64`, a tekst wchodził tam jako zero. Cicha zła liczba
jest gorsza niż brak funkcji, więc teraz jest **jawna odmowa**:

```
ERR sum/min/max/avg na kolumnie tekstowej nieobslugiwany (liczylibysmy 0 zamiast wartosci)
```

Pilnuje jej `make check` (3 zapytania w `EXPECT_ERR`): test sprawdza, że odmowa
nie zniknęła po cichu.

### Testy

`make check` — **48/48** (12 nowych: `count(*)`/`count(kol)`/`sum`/`avg`/`min`+`max`
złożone przez `AND`, `HAVING` z `LIMIT`, `HAVING` na całej tabeli bez `GROUP BY`
(z wynikiem i bez), pełny zestaw 6 agregatów + `HAVING` wymuszający wariant sortujący,
oraz 3 jawne odmowy). `make check-overflow` — **22/22** (`HAVING` na tabeli
z rekordami w stronach overflow).

### Czego `HAVING` nadal nie robi

- brak wyrażeń: `HAVING sum(n) / 2223 > 0` → `ERR HAVING: …` (potrzebny parser arytmetyki),
- literały tekstowe w `HAVING` (`HAVING min(cat) > 'cat5'`) — nieobsługiwane
  (a `min/max` na tekście i tak jest jawnie odrzucane),
- kolejność grup przy `GROUP BY` po kolumnie **tekstowej** to porządek skrótu, więc
  `HAVING … LIMIT n` po tekście daje inny podzbiór grup niż sqlite3 (dla kolumn
  liczbowych — zgodny). To ograniczenie sprzed etapu 8, opisane w `SQL-SUBSET.md`.

## Etap 9 — pełny `LIKE`, `BETWEEN`, `DISTINCT` w agregacie, `LIMIT -1`

Sonda na `bench.db` (20 zapytań, `build/sqlsh` vs `sqlite3`) pokazała cztery realne
braki i dwa podejrzane zachowania. Wszystkie cztery braki są zamknięte.

### `LIKE`: koniec z „tylko `prefiks%`”

Wcześniej `_` i `%` w środku wzorca kończyły się odmową, więc `LIKE 'c%t1%'` czy
`LIKE '%at12'` były nieużywalne. Teraz działa klasyczny matcher zachłanny
z nawrotem do ostatniego `%` (`like_match`), więc `%` i `_` mogą stać w dowolnym
miejscu, także kilka razy. `_` to dokładnie **jeden bajt** (a `sqlite3` liczy znaki
UTF-8 — dla wzorca ze `_` i tekstu ASCII wynik jest ten sam). ASCII bez różnicy
wielkości liter, `ESCAPE` nieobsługiwany, `BLOB` nie pasuje. Wzorce nie używają
indeksu (`idx_bounds` obsługuje tylko klucze całkowite) — `LIKE 'cat1%'` na 200 tys.
wierszy to 34 ms.

### `BETWEEN`

`kol BETWEEN a AND b` to `>= a AND <= b` — zajmuje dwa wpisy warunku (`_wc_op` 5 i 3),
a każdy wpis dostaje nazwę kolumny, bo `resolve_all()` rozwiązuje nazwy per wpis
(pierwsza wersja tego nie robiła i całe zapytanie kończyło się `ERR nieznana kolumna`).
`NOT BETWEEN` (i `NOT LIKE`) to alternatywa, a `WHERE` mamy tylko w koniunkcji —
jawne `ERR` (kod 45) zamiast policzenia połowy warunku.

### `count(DISTINCT x)` i `sum(DISTINCT x)`

Wcześniej `DISTINCT` wewnątrz agregatu kończył się `ERR parser 4`. Teraz:

- `min/max/avg` z `DISTINCT` to to samo co bez `DISTINCT` (tak samo w `sqlite3`), więc
  `DISTINCT` jest tam po prostu ignorowane; `count(DISTINCT *)` → jawne `ERR`;
- zbiór „już widzianych wartości” jest **jeden na zapytanie**, a sygnatura 128-bit
  zawiera **numer grupy** (`_ags_gid`) i numer wpisu projekcji — dzięki temu działa
  i przy grupowaniu haszem (grupy przeplatane), i w wariancie sortującym, bez
  wymuszania którejkolwiek ścieżki (pierwsza wersja czyściła zbiór na granicy grup,
  ale to zmuszało do sortowania i gubiło kolejność `ORDER BY`);
- wartości liczbowe: `1` i `1.0` to ta sama wartość (jak w SQL), teksty są haszowane
  po **całej** wartości, nie po 512-bajtowym prefiksie;
- limit 524288 par (grupa, wartość) — powyżej jawne `ERR` (kod 46), nie cicha bzdura.

### `LIMIT -1` i mylące komunikaty

`LIMIT -1 OFFSET 3` dawał `ERR LIKE: obslugiwany tylko wzorzec 'prefiks%'...` — kod
błędu `13` był **współdzielony** przez parser `LIMIT` i parser `LIKE`, więc komunikat
pochodził z innego zapytania (bufor `_perr_msg`). Kody są rozdzielone (`LIKE` 42/43,
`IN` 41, `HAVING` 44, `BETWEEN` 45, `LIMIT` 30), a `LIMIT -1` znaczy teraz
„bez limitu”, jak w `sqlite3`.

### Przy okazji: cicho zła kolejność grup po tekście

Test `GROUP BY cat ORDER BY cat` zwracał `cat50, cat51, cat52, …` zamiast
`cat0, cat1, cat10, …` — grupy sortowały się po skrócie FNV klucza grupy, nie
leksykograficznie. To nie był błąd etapu 9, tylko stary błąd, który wyszedł przy
porównywaniu wyników „linia w linię” (dotąd `make check` porównywał multizbiór
i tego nie widział). Teraz:

- wariant główny (`group_hash`) sortuje grupy po **tekście** (`srt_push_txt`,
  `_srt_txt`), z `ASC`/`DESC` i `LIMIT/OFFSET`;
- wariant zapasowy (ponad 2048 grup) grupuje po skrócie, więc `GROUP BY <tekst>`
  + `ORDER BY <ten tekst>` **odmawia** (kod 47) zamiast podać złą kolejność;
- `make check` ma nową listę `STRICT_ORDER` — dla tych zapytań porównuje wynik
  wiersz po wierszu, nie jako multizbiór, więc ta klasa błędu nie przejdzie po cichu.

### Testy

`make check` — **67/67** (19 nowych: 5× `LIKE` ze `_`/`%` w środku i wielkością liter,
4× `BETWEEN` (liczby, tekst, `AND` z innym warunkiem), 8× `DISTINCT` w agregacie
(w tym `GROUP BY` + `HAVING`), `LIMIT -1`, kolejność grup po tekście + 2 jawne odmowy).
`check-overflow` 22/22, `check-refuse` 11/11, `check-page` 7/7, bateria 13/13 bez zmian.
Czasy na `bench.db` (200 tys. wierszy): `GROUP BY cat` 41 ms, `count(DISTINCT n)`
w grupach 72 ms, `LIKE 'c%t1%'` 34 ms.

### Czego `DISTINCT` w agregacie nie robi

- rozstrzyga odciskiem 128-bit, nie porównaniem bajt w bajt (kolizja teoretyczna, 2^-128);
- limit 524288 par (grupa, wartość) — przy szerszym `DISTINCT` jawne `ERR`;
- `count(DISTINCT * )`, `avg(DISTINCT …)` z tekstem, `DISTINCT` + `ORDER BY` po
  agregacie — nadal poza zakresem (jawne `ERR` albo brak takiej konstrukcji w parserze).

## Etap 10 — `min`/`max` po tekście, kolejność `BLOB` vs `TEXT`

Trzy ciche błędy w jednym miejscu: porządek wartości i tożsamość wartości
w `GROUP BY`/`DISTINCT`. Wszystkie trzy były w kodzie od etapu 6/7 i żaden nie
wychodził w `make check`, bo testy porównywały multizbiór i nie mieszały typów.

### `BLOB` sortowany jak tekst (cicho zła kolejność)

`ORDER BY cat` w kolumnie tekstowej z BLOB-ami dawał porządek **samych bajtów**.
W sqlite3 to nie tak: `BLOB` jest zawsze **po** `TEXT`, niezależnie od zawartości
(porządek klas wartości: `NULL` < liczba < `TEXT` < `BLOB`). Na bazie
`'zzz', X'616263', 'abc', X'41', 'AAA', X'7a7a7a'` wychodziło
`4|A 5|AAA 2|abc 3|abc 6|zzz 1|zzz` zamiast `5|AAA 3|abc 1|zzz 4|A 2|abc 6|zzz`.

Naprawa: klucz sortowania niesie **klasę** w dwóch młodszych bitach długości
(`k1 = długość * 4 + klasa`), a oba komparatory (`srt_less` dla kopca i
`srt_key_less` dla top-N) porównują najpierw klasę, potem wartość. Przy okazji:
kolumna tekstowa może trzymać `NULL` (klasa 0) i liczby (klasa 1 — porównywane
liczbowo), więc `srt_push_txt` rozgałęzia się po typie serial wartości.

Drugi błąd tej samej rodziny: `key_of()` liczyło skrót klucza grupy przez
`col_text_raw()`, a ta funkcja dla BLOB-a zwraca **wskaźnik 0 i długość 0** —
więc wszystkie BLOB-y w kolumnie wpadały do JEDNEJ grupy (`GROUP BY cat` na dwóch
BLOB-ach `X'41'`, `X'42'` dawało jedną grupę zamiast dwóch). Teraz bajty idą przez
`col_bytes_raw()`, a klasa wchodzi do skrótu, więc `TEXT 'abc'` i `BLOB X'616263'`
to dwie różne wartości — jak w sqlite3.

### `min`/`max` na kolumnie tekstowej

Wcześniej jawna odmowa („liczylibyśmy 0 zamiast wartości”). Teraz liczymy
prawdziwy porządek wartości: klasa, potem bajty po całej wartości (`txt_cmp_raw`).
Wartość trzymana w buforze 16 kB na wpis projekcji; dłuższa → jawne `ERR` (kod 48).
`sum`/`avg` po tekście nadal odmawiane, `min(cat)` w `HAVING` też (kod 49) —
`HAVING` porównuje agregat z **liczbą**.

Wybór ścieżki: przy `min`/`max` na tekście **nie** używamy tablicy mieszającej
(w slocie 6×i64 na agregat nie ma miejsca na wartość tekstową), więc zapytanie idzie
wariantem sortującym: 0,41 s vs 0,03 s dla `GROUP BY cat` na 200 tys. wierszy.
Poprawność ta sama, różnica tylko w czasie.

Przy okazji wyszedł błąd w wariancie sortującym: po przeniesieniu `use_pinned()`
przed sprawdzenie granicy grupy `print_group()` poprzedniej grupy przestawiał
wczytany rekord i agregacja czytała **cudzy wiersz** (`cat0|cat0, cat1|cat0,
cat10|cat1` — przesunięcie o jedną grupę). Teraz wiersz jest wczytywany ponownie
przed `agg_add_all()`.

I trzeci: wariant sortujący przy `GROUP BY <tekst> ORDER BY <tekst>` **odmawiał**
(kod 47) — teraz sortuje grupy po wartości (`srt_push_txt`), a granice grup
rozpoznaje po skrócie `key_of`, więc ograniczenie zniknęło.

### Testy

`make check` — **75/75** (8 nowych: `min`/`max` po tekście bez grupowania, w grupach
po liczbie i po tekście, `count(DISTINCT cat)` + `min`/`max` razem, oraz 3 jawne
odmowy: `sum(cat)`, `avg(cat)`, `min(cat)` w `HAVING`). `make check-overflow` —
**25/25** (3 nowe: `ORDER BY cat` z BLOB-em w bazie z rekordami 100 kB,
`count(DISTINCT cat)` z tekstem i BLOB-em o wspólnych bajtach, `GROUP BY` po nich).
Reszta baterii bez zmian (refuse 11/11, page 7/7, tx/ins/dml/del/sys/index/mass OK).

### Czego nadal nie ma

- `min`/`max` po tekście dłuższym niż 16 kB → `ERR` (kod 48),
- `min`/`max` po tekście w `HAVING` → `ERR` (kod 49),
- `sum`/`avg` po tekście → `ERR` (bez zmian),
- tekst w kolumnie o powinowactwie liczbowym nadal czytamy jak liczbę (`load_col`
  dispatch po typie zadeklarowanym) — to osobny temat, nie ruszany w tym etapie.

## Etap 11 — `NOT BETWEEN`, `LIKE … ESCAPE`, `ORDER BY <numer>` / `<agregat>`, szybszy sorter

Pięć funkcjonalności z kolejki plus dwa ciche błędy, które wyszły przy testowaniu
`ORDER BY` — oba dawały zły wynik bez żadnego komunikatu.

### `NOT BETWEEN`

W etapie 9 świadomie odmawialiśmy: `NOT BETWEEN` to alternatywa (`x < lo` ALBO
`x > hi`), a `WHERE` mamy tylko w koniunkcji. Okazuje się, że alternatywa jest
*w środku jednego warunku*, nie między warunkami — więc wystarczy trzymać go jako
parę wpisów (op 12 = dolna granica, op 13 = górna) i ocenić obie granice przy
jednym porównaniu. Zakresy (`idx_bounds`) nadal korzystają tylko z wpisów `>=`/`<=`,
więc `NOT BETWEEN` idzie skanem — poprawność przed optymalizacją.

### `LIKE … ESCAPE 'c'`

Matcher dostał piąty argument: znak ESCAPE. Znak po nim traci znaczenie wieloznaku
(`'cat!_1' ESCAPE '!'` szuka literalnego `_`), a `ESCAPE` musi mieć **dokładnie
jeden znak** (dłuższy → jawne `ERR`, kod 43). Wzorzec kończący się znakiem ESCAPE
nie pasuje do niczego.

### `ORDER BY <numer>` i `ORDER BY <agregat>`

- `ORDER BY 2 DESC` — numer pozycji w projekcji (przy `SELECT *` numer oznacza
  kolumnę tabeli). Numer spoza projekcji → jawne `ERR`.
- `ORDER BY count(*) DESC`, `ORDER BY sum(n)`, `ORDER BY avg(val)` — porządek
  **grup** po wartości agregatu. Agregatu nie musi być w `SELECT` (dopisujemy ukryty
  wpis, ta sama maszyneria co `HAVING`). Realizacja: tablica mieszająca zbiera grupy
  ponownie z kluczem = wartość agregatu (`agg_sort_key`: `count` wprost, `sum`/`min`/
  `max`/`avg` przez `key_f64`, więc porządek jest monotoniczny), slot grupy jedzie
  w polu `k1` wpisu sortownika. `LIMIT/OFFSET` i `HAVING` działają bez zmian.
  Odmowy: agregat spoza limitu 4 (kod 50), wariant sortujący — ponad 2048 grup albo
  `min/max` po tekście (50), `ORDER BY <agregat>` bez agregatu w `SELECT` (51).

### Dwa ciche błędy w `ORDER BY` (starsze niż etap 11)

1. **`ORDER BY <kolumna z indeksem> DESC` z górną granicą zakresu.** Gdy plan
   odrzucał skan wstecz indeksu, `plan_index()` wychodził wcześnie **nie czyszcząc**
   `_ix_ord`, `_ix_cov` i `_ix_ocol`. Exec widział `_ix_ord == 1` i wyłączał
   sortowanie (wynik w kolejności skanu — zła kolejność), a tryb „pokrywający”
   kazał wypisywać klucz indeksu zamiast rowidu
   (`WHERE n = 999 ORDER BY n DESC` dawało `999|999` zamiast `2927|999`).
2. **Remisy kluczy przy `DESC`.** Rozstrzygaliśmy je zawsze rowidem rosnąco, a
   `sqlite3` dopisuje rowid do klucza **z tą samą flagą kierunku**. Teraz przy
   `DESC` większy rowid idzie pierwszy — dzięki temu `ORDER BY n DESC LIMIT 3`
   zwraca ten sam podzbiór wierszy co `sqlite3` przy remisach. (Przy `LIMIT`
   przecinającym remis nadal mogą wyjść inne wiersze, gdy sqlite3 wybierze inny
   plan — kolejność remisów jest w SQL nieokreślona; nasza jest deterministyczna.)

### Szybszy sorter

Kopiec zastąpiony quicksortem: mediana z trzech jako pivot, sortowanie przez
wstawianie dla zakresów ≤12 wpisów, rekurencja **zawsze w mniejszą połowę**
(głębokość stosu O(log n), brak ryzyka przy danych „złośliwych”). Wskaźnik na arenę
sortownika jest cache'owany (`srt_base()`), bo `sys.slice_ptr()` w każdym porównaniu
to realny koszt przy 200 tys. wpisach. Kopiec został tam, gdzie jest lepszy:
`LIMIT` + `ORDER BY` → kopiec top-N o rozmiarze `LIMIT`.

Czasy na `bench.db` (200 tys. wierszy): pełne `ORDER BY val` 0,35 → **0,30 s**,
`ORDER BY cat` 0,52 → **0,37 s**, `ORDER BY n DESC` 0,114 s (ścieżka indeksu).

### Testy

`make check` — **89/89** (14 nowych: 3× `NOT BETWEEN`, 3× `LIKE … ESCAPE`,
2× `ORDER BY <numer>`, 5× `ORDER BY <agregat>` w różnych wariantach, 2 strict-order
na `DESC` z zakresem, 2 jawne odmowy: `ESCAPE` dłuższy niż znak i numer spoza
projekcji). Reszta bez zmian: `check-overflow` 25/25, `check-refuse` 11/11,
`check-page` 7/7, tx/ins/dml/del/sys/index/mass/names/real/sqlite OK.

### Czego nadal nie ma

- `ORDER BY a, b` (wiele kolumn) — klucz sortownika ma dwa pola, z czego w trybie
  tekstowym oba są zajęte (wskaźnik + długość/klasa),
- `ORDER BY <agregat>` w wariancie sortującym (ponad 2048 grup, `min/max` po tekście),
- `ESCAPE` wieloznakowy (w `sqlite3` też jest błędem, więc to nie brak, tylko zgodność).
