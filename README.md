# StrataSQL

**Czytnik i analityka plików SQLite napisane w [STRATA](https://github.com/psiergiejuk/Strata)** — read-only,
zero zależności, bez SQLite w środku. Czyta plik `.db` bezpośrednio: nagłówki stron, varinty,
B-drzewa tabel i indeksów, rekordy z serial types — i odpowiada na podzbiór SQL.

```
SELECT cat, count(*), sum(n) FROM t WHERE n > 500
```

na bazie 200 000 wierszy: **22,6 ms** w StrataSQL vs **86,3 ms** w `sqlite3 3.46.1` (te same dane, `taskset -c 0`).

[![CI](https://github.com/psiergiejuk/StrataSQL/actions/workflows/ci.yml/badge.svg)](https://github.com/psiergiejuk/StrataSQL/actions/workflows/ci.yml)

## Status

| etap | zakres | stan |
|---|---|---|
| 1 | otwarcie pliku, strony, varinty, kursor tabeli, schemat, alias `rowid` | ✅ |
| 2 | `SELECT` z projekcją, `WHERE`, `ORDER BY`, `LIMIT`, agregatami | ✅ |
| 3 | seek po rowid, kursor indeksu, top-N, `GROUP BY` | ✅ |
| 4a | odwrotny skan indeksu, indeks pokrywający, haszowany `GROUP BY`, leksykograficzny `ORDER BY` tekstu | ✅ |
| 4b | `DISTINCT`, `JOIN`, podzapytania | ⬜ |
| 5.0 ✅ | **enkoder strony**: przepisanie każdej strony w formie kanonicznej (`make check-page`) | ✅ |
| 5.1 ✅ | **dziennik rollback + atomowy commit** w formacie SQLite, odtwarzanie po awarii (`make check-tx`) | ✅ |
| 5.2 ✅ | **`INSERT`**: wstawianie w liściu, podziały stron, propagacja do korzenia, nowy korzeń, utrzymanie indeksu (`make check-ins`) | ✅ |
| 5.3 ✅ | **`DELETE`/`UPDATE` + freelist**: usuwanie w miejscu, separatory, klucze promowane w indeksie, odzysk stron (`make check-del`) | ✅ |
| 5.4 ✅ | **SQL DML** z `BEGIN/COMMIT/ROLLBACK` w `sql.core` + powłoka `sqlsh` (`make check-dml`) | ✅ |
| 5.5 | scalanie stron, `UNIQUE`, indeksy wielokolumnowe (utrzymanie w zapisie) | ⬜ |
| 5.6 ✅ | **balansowanie liści indeksu**: rozlanie do prawego sąsiada zamiast podziału (2225 → 1918 stron po `UPDATE`+`DELETE`) | ✅ |
| 5.8 ✅ | `!=` (alias `<>`), **naprawa `ORDER BY id DESC`** (zwracał rosnąco — cicho błędny), scalanie liści sprawdzone i wycofane (wynik negatywny, patrz `docs/PROGRESS.md`) | ✅ |
| 6 ✅ | **overflow pages i BLOB**: rekordy do 256 kB czytane z łańcucha stron overflow, tekst/BLOB w całości, sortowanie i `GROUP BY` takich wierszy (`make check-overflow`) | ✅ |
| 7 ✅ | **`DISTINCT`, `IN`, `LIKE 'prefiks%'`, `LIMIT n OFFSET m`**, `LIMIT` przy `GROUP BY`, `BLOB` > `TEXT` w porównaniach, teksty porównywane po całej długości | ✅ |
| 8 ✅ | **`HAVING`** (agregaty także nieobecne w `SELECT`, obie ścieżki `GROUP BY`, `LIMIT/OFFSET` po odsianiu grup) + jawna odmowa dla `sum/min/max/avg` na kolumnie tekstowej | ✅ |
| 9 ✅ | **pełny `LIKE`** (`%` i `_` w środku), **`BETWEEN`**, **`count(DISTINCT x)`/`sum(DISTINCT x)`** (także przy `GROUP BY`), **`LIMIT -1`**, naprawa **kolejności grup po kolumnie tekstowej** (`GROUP BY cat ORDER BY cat` dawało porządek skrótu) | ✅ |
| 11 ✅ | **`NOT BETWEEN`**, **`LIKE … ESCAPE`**, **`ORDER BY <numer>`**, **`ORDER BY <agregat>`** (`ORDER BY count(*) DESC`), **szybszy sorter** (quicksort zamiast kopca: 0,35→0,30 s), naprawa **`ORDER BY <kolumna indeksu> DESC` z zakresem** (czytało klucz zamiast rowidu — cicho zły wynik) i **remisów przy `DESC`** (rowid wg kierunku, jak w `sqlite3`; `make check`: 89/89) | ✅ |
| 10 ✅ | **`min`/`max` na kolumnie tekstowej** (porządek `liczba < TEXT < BLOB`), **`BLOB` vs `TEXT` w `ORDER BY`** ( było: BLOB sortowany jak tekst — cicho zła kolejność), **`TEXT` i `BLOB` jako różne wartości** w `GROUP BY`/`DISTINCT` (były zlewane w jedną grupę), `GROUP BY <tekst> ORDER BY <tekst>` w wariancie sortującym (`make check`: 75/75) | ✅ |
| 5.7 ✅ | **jawne odmowy**: WAL, `UNIQUE`, `CHECK`, `FOREIGN KEY`, `COLLATE`, `AUTOINCREMENT`, dodatkowe indeksy, triggery, indeks wielokolumnowy (`make check-refuse`) | ✅ |

**13/13 kontroli zielonych**, `make check` porównuje **89/89 zapytań** (w tym 7 jawnych odmów), `make check-overflow` **25/25**
(długie rekordy, BLOB), `make check-refuse` **11/11** odmów dla konstrukcji, których zapis nie utrzyma,
kursor indeksu sprawdzony w obie strony (`make check-index`), enkoder strony na 1847 stronach
(`make check-page`), dziennik i trwałość w 7 scenariuszach (`make check-tx`) — w tym **dziennik naszej roboty
odtwarzany przez `sqlite3` i dziennik `sqlite3` odtwarzany przez nasz kod**, za każdym razem
z plikiem identycznym bajt w bajt.

## Szybki start

```bash
# 1. kompilator STRATA (v0.9.100 = 9f9e280) + patch tablic [N]f64
scripts/setup-strata.sh ../Strata        # clone + checkout + wszystkie patche z patches/ + make bootstrap

# 2. baza testowa + programy + porównanie z sqlite3
make db build check

# 3. kontrole: kursor indeksu (przód vs tył), warstwa systemowa zapisu, pomiar czasu
make check-index
make check-sys
make bench
```

Ścieżkę do kompilatora można nadpisać: `make STRATA=/ścieżka/build/strata …`.
Bez patcha działa wszystko poza **agregatami** i tablicami `var a: [N]f64` — patrz
[docs/BUGS-STRATA.md](docs/BUGS-STRATA.md).

## Co jest obsługiwane

```sql
SELECT [DISTINCT] * | kolumna[, ...] | rowid | id (alias PK)
       count(*) | count(kol) | sum | min | max | avg
FROM tabela
[WHERE kol {= != > >= < <=} literal [AND ...]]
[WHERE kol [NOT] IN (literał, ...)]         -- do 16 wartości
[WHERE kol [NOT] LIKE 'wzorzec']            -- `%` dowolny ciąg, `_` jeden bajt
[WHERE kol [NOT] BETWEEN literał AND literał]
[WHERE kol [NOT] LIKE 'wzorzec' [ESCAPE 'znak']]
[GROUP BY kol]
[HAVING agregat {= != < <= > >=} liczba [AND ...]]
[ORDER BY { kol | numer | agregat } [ASC|DESC]]
[LIMIT n [OFFSET m] | LIMIT m, n]           -- n = -1: bez limitu
```

- literały: liczby całkowite, zmiennoprzecinkowe, tekst w apostrofach;
- **rekordy większe niż strona** (do 256 kB) czytane z łańcucha stron overflow —
  długi tekst i BLOB wychodzą w całości, także przy `ORDER BY` i `GROUP BY`;
- **`HAVING`** — filtr po agregatach (`count(*)`, `count(kol)`, `sum`, `min`, `max`,
  `avg`), także po agregacie nieobecnym w `SELECT`; działa w obu ścieżkach `GROUP BY`
  i przy agregacie bez grupowania;
- **`DISTINCT`** (także wielokolumnowy), **`DISTINCT` w agregacie**
  (`count(DISTINCT x)`, `sum(DISTINCT x)`), **`IN (...)`**, **`LIKE`** z `%` i `_`
  w dowolnym miejscu (bez rozróżniania wielkości liter, jak `sqlite3`),
  **`BETWEEN a AND b`** oraz **`LIMIT n OFFSET m`** / `LIMIT m, n` —
  `LIMIT` działa też przy `GROUP BY`, a `LIMIT -1` znaczy „bez limitu”;
- **`min`/`max` na kolumnie tekstowej**: porządek `liczba < TEXT < BLOB`,
  teksty porównywane po całej wartości; `BLOB` w `ORDER BY` sortuje się po tekście,
  a `TEXT` i `BLOB` o tych samych bajtach to **różne** wartości (w `GROUP BY`,
  `DISTINCT` i w porządku sortowania);
- porównania tekstów idą po **całej wartości** (nie po 256-bajtowym prefiksie),
  a kolejność klas wartości jest jak w SQLite: `BLOB` > `TEXT`;
- plan dostępu: **seek po rowid**, **kursor indeksu** (w przód i **wstecz**),
  **indeks pokrywający** (bez czytania tabeli), skan sekwencyjny; wybór poprzedza
  **sonda kosztowa** (indeks opłaca się tylko dla małego zakresu);
- `ORDER BY` po kolumnie z indeksem: wynik leci prosto z indeksu, bez sortowania,
  z przerwaniem na `LIMIT` (Q5: 2,14 ms → 62 µs);
- `ORDER BY` po kolumnie tekstowej: **prawdziwy porządek leksykograficzny** (bajty
  z pliku przez `mmap`), nie skrót haszujący;
- `LIMIT` z `ORDER BY` to **top-N** (kopiec o rozmiarze `LIMIT`, nie pełny sort);
- `GROUP BY`: **tablica mieszająca** w jednym przebiegu (Q10: 179 ms → 40,5 ms),
  z wariantem zapasowym (sortowanie) przy >4 agregatach lub >2048 grupach;
- błędy: nieznana kolumna → `ERR`, mieszanie kolumn z agregatami bez `GROUP BY` → `ERR`
  (zgodnie z semantyką SQL, zamiast cichych bzdur).

Szczegóły i ograniczenia: [docs/SQL-SUBSET.md](docs/SQL-SUBSET.md).

## Wyniki (200k wierszy, best-of-5, `taskset -c 0`)

Baza na tmpfs, warm cache (`make bench`). Na FUSE (`/home/user` w tym sandboksie)
SQLite płaci ~1 ms kary za każdy niecache'owany odczyt, a StrataSQL nie — dlatego `make bench`
kopiuje bazę do `/tmp` przed pomiarem.

| # | zapytanie | StrataSQL | SQLite 3.46.1 | |
|---|---|---|---|---|
| Q1 | `SELECT * LIMIT 3` | 4 µs | 5 µs | ≈ |
| Q2 | `WHERE n > 990 ORDER BY rowid LIMIT 5` | 55 µs | 26 µs | 2,1× wolniej |
| Q3 | `count(*), sum(val), sum(n) WHERE n > 500` | **22,6 ms** | 86,3 ms | **3,8× szybciej** |
| Q4 | `WHERE cat = 'cat7' LIMIT 4` | 31 µs | 22 µs | 1,4× wolniej |
| Q5 | `WHERE n >= 999 ORDER BY n DESC` | 62 µs | 52 µs | 1,2× wolniej |
| Q6 | `min(n), max(n), avg(n)` | 24,2 ms | 17,8 ms | 1,4× wolniej |
| Q7 | `WHERE id >= 199998` (seek rowid) | 8 µs | 5 µs | ≈ |
| Q8 | `ORDER BY val DESC LIMIT 3` | 21,0 ms | 13,0 ms | 1,6× wolniej |
| Q9 | `… WHERE n >= 995 GROUP BY cat` | 6,7 ms | 1,6 ms | 4,3× wolniej |
| Q10 | `… GROUP BY cat` (cała tabela) | **40,5 ms** | 72,7 ms | **1,8× szybciej** |
| Q11 | `ORDER BY cat` (tekst, 1206 w.) | 7,4 ms | 1,5 ms | 4,9× wolniej |
| Q12 | `ORDER BY cat DESC` (tekst, 617 w.) | 3,6 ms | 0,68 ms | 5,3× wolniej |
| Q13 | `ORDER BY val ASC LIMIT 3` | 20,9 ms | 12,8 ms | 1,6× wolniej |

**Skan tabeli i haszowany `GROUP BY` są szybsze niż SQLite** (agregaty z filtrem 3,8×,
`GROUP BY` na całej tabeli 1,8×). Przegrywamy tam, gdzie SQLite ma dojrzałe
struktury pomocnicze: sorter z limitem, indeksy pokrywające z wieloma kolumnami
i automatyczne indeksy grupujące. Część z tego nadrobiliśmy w etapie 4a — patrz niżej.

### Co dał etap 4a (ten sam sprzęt, przed → po)

| # | przed | po | zmiana |
|---|---|---|---|
| Q5 `ORDER BY n DESC` | 2 138 µs | **62 µs** | 34× szybciej (skan wstecz + indeks pokrywający) |
| Q10 `GROUP BY cat` (200k) | 178 775 µs | **40 535 µs** | 4,4× szybciej (haszowanie) |
| Q9 `GROUP BY` filtrowane | 6 949 µs | 6 715 µs | bez zmian |
| Q8 `ORDER BY val DESC LIMIT 3` | 19 602 µs | 20 981 µs | 7% wolniej (wpis 24→32 B) |
| Q11–Q13 | — | nowe | `ORDER BY` tekstu leksykograficznie, sortowanie rosnące |

## Struktura

```
core/            źródła STRATA
  db.core          warstwa pliku: strony, varinty, kursor tabeli, kursor indeksu (w przód/wstecz), schemat
  sql.core         lekser, parser, plan dostępu i wykonanie podzbioru SQL
  q.core           sterownik zapytań testowych (18)
  qt.core          sterownik pomiarowy (best-of-5)
  idx_scan_check   kontrola kursora indeksu: skan w przód vs wstecz
  t1.core          demo etapu 1 (schemat + 3 wiersze + agregat)
  scan.core        pierwszy pilot (monolit, punkt odniesienia)
  syscall_check    kontrola warstwy systemowej zapisu (pread64/fsync/msync/mmap RW)
  pgtest.core      etap 5.0: enkoder strony — przepisuje każdą stronę w formie kanonicznej
  wr.core          etap 5.1: open_rw, dziennik rollback, begin/commit/rollback/recover
  wr_check.core    etap 5.1: scenariusze rollback/commit/awaria/odtworzenie
  bt.core          etap 5.2: bufor stron, wstawianie w miejscu, podziały, indeks, kodowanie rekordów
  ins_check.core   etap 5.2: wstawianie N wierszy transakcją (także tryb awarii)
  dml_check.core   etap 5.3: DELETE/UPDATE/freelist w transakcji (także tryb awarii)
  repro_*.core     reproduktory błędów kompilatora STRATA (m.in. repro_buf_f64.core = BUG #3)
tools/
  gen.py           generator bazy (200k wierszy, seed 42)
  check.py         porównanie wyników z sqlite3 (multizbiór + tolerancja)
  check_page.py    odbiór 5.0: integrity_check, dump, idempotencja, zapis przez sqlite3
  check_tx.py      odbiór 5.1: rollback/commit/awaria/podarta strona/ucięty dziennik
  check_ins.py     odbiór 5.2: 5000 INSERT, awaria flush->commit, czas vs sqlite3
  check_del.py     odbiór 5.3: DELETE/UPDATE/freelist, awaria, czas vs sqlite3
benchmarks/
  ref_all.c        te same zapytania przez C API SQLite
docs/
  PROGRESS.md      dziennik prac, wszystkie pomiary, lekcje o STRATA
  BUGS-STRATA.md   błędy kompilatora znalezione przy okazji (+ reproduktory)
  SQL-SUBSET.md    dokładny zakres SQL i ograniczenia
  ZAPIS.md         audyt zapisu: co jest, czego brakuje, plan etapu 5
scripts/
  setup-strata.sh  kompilator STRATA w wersji pinowanej + patch
  github-meta.sh   opis i tematy repozytorium (przez `gh`)
patches/
  strata-f64-array-fix-2026-12-20.patch              tablice [N]f64 (naprawa błędu, brak w 9f9e280)
.github/workflows/ci.yml
```

## Co dalej

0. **zapis** — audyt i plan krok po kroku: [docs/ZAPIS.md](docs/ZAPIS.md) (zaczynamy od dziennika
   i atomowego commitu, bo bez tego reszta jest nieodpowiedzialna),
1. indeksy wielokolumnowe i pokrywające (`WHERE a=? AND b=?`),
2. zapis rekordów z overflow (dziś `INSERT`/`UPDATE` przyjmują tylko rekord
   mieszczący się w komórce strony; dłuższy literał → jawna odmowa),
4. wyrażenia w `HAVING` (`sum(n)/2223 > 0`), funkcje skalarne (`upper`/`lower`/
   `substr`), `ORDER BY a, b` — dziś jawne odmowy (`ORDER BY` po wielu kolumnach),
5. `JOIN`, podzapytania — świadomie poza zakresem.

Pierwszeństwo ma to, co daje mierzalny efekt: pozycja 1 zmienia plan dostępu.

## Licencja

Apache-2.0 (jak STRATA).
