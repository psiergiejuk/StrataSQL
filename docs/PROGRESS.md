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
