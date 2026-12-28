# Zakres SQL i ograniczenia

StrataSQL nie jest pełnym SQLite — to świadomie wąski, ale prawdziwy podzbiór,
w którym każda konstrukcja jest zweryfikowana porównaniem z `sqlite3` (`make check`).

## Gramatyka

```
SELECT [DISTINCT] <projekcja>
FROM   <tabela>
[ WHERE   <warunek> [AND <warunek> ...] ]
[ GROUP BY <kolumna> ]
[ HAVING <agregat> {= != < <= > >=} <liczba> [AND ...] ]
[ ORDER BY { <kolumna> | <numer> | <agregat> } [ASC|DESC] ]
[ LIMIT   <n> [OFFSET <m>] | LIMIT <m>, <n> ]      -- n = -1: bez limitu

<projekcja> ::= * | <element>[, <element> ...]
<element>   ::= <kolumna> | rowid | <agregat>
<agregat>   ::= count(*) | count([DISTINCT] <kolumna>) | sum([DISTINCT] <kolumna>)
              | min([DISTINCT] <kolumna>) | max([DISTINCT] <kolumna>)
              | avg([DISTINCT] <kolumna>)
<warunek>   ::= <kolumna> {= != < <= > >=} <literał>
              | <kolumna> IS [NOT] NULL
              | <kolumna> [NOT] IN ( <literał> [, <literał> ...] )
              | <kolumna> [NOT] LIKE '<wzorzec>' [ESCAPE '<znak>']
                                                          -- % = ciąg, _ = jeden bajt
              | <kolumna> [NOT] BETWEEN <literał> AND <literał>
<literał>   ::= liczba całkowita | liczba zmiennoprzecinkowa | 'tekst'
```

## Semantyka i decyzje

- **`id` = `rowid`**: kolumna z `INTEGER PRIMARY KEY` jest aliasem rowidu (w rekordzie leży
  NULL), więc `WHERE id >= x` korzysta z seeku, a projekcja pokazuje wartość rowidu.
- **`GROUP BY`**: obsługiwany z agregatami; kolumny w projekcji muszą być kolumną grupową
  (inaczej `ERR`). Realizacja: **tablica mieszająca** w jednym przebiegu (do 4 agregatów
  i 2048 grup); powyżej tego wariant zapasowy: sort po kluczu grupy + agregacja grupa po grupie.
  Kolejność grup w wyniku jest ustalona (po kluczu grupy: liczbowo, a dla kolumny
  **tekstowej leksykograficznie** — `ORDER BY cat` daje `cat0, cat1, cat10, …`,
  nie porządek skrótu FNV, jak było do etapu 9). `ORDER BY` po agregacie nadal nie ma.
  Oba warianty (tablica mieszająca i sortowanie + agregacja grup po kolei) sortują
  grupy po wartości klucza, więc `GROUP BY <tekst> ORDER BY <ten tekst>` daje
  porządek leksykograficzny. Wyjątek wydajnościowy: gdy w `SELECT` jest `min`/`max`
  na tekście, idziemy wariantem sortującym (w slocie tablicy mieszającej nie ma
  miejsca na wartość tekstową) — poprawność bez zmian, ok. 13× wolniej
  (0,41 s vs 0,03 s na 200 tys. wierszy).
- **Mieszanie kolumn i agregatów bez `GROUP BY`** → `ERR` (zamiast cichego zwrotu bzdur).
- **Nieznana kolumna / tabela** → `ERR` (jak `sqlite3`).
- **`NULL`**: pomijany w `count(kol)`, `sum`, `min`, `max`, `avg` (jak w SQL).
- **Formatowanie liczb**: 6 miejsc po przecinku z zaokrągleniem (jak domyślny output `sqlite3`).
- **`DISTINCT`**: zbiór sygnatur 128-bit (dwa skróty) po typach i wartościach
  rzutowanych kolumn (`TEXT 'abc'` i `BLOB X'616263'` to **różne** wartości — typ
  serial wchodzi do sygnatury); `DISTINCT` nie wymusza sortowania (kolejność jak `ORDER BY`
  albo skan). Różnica typów `1` vs `1.0` daje różne sygnatury — w `sqlite3` to ta
  sama wartość. `DISTINCT` z `GROUP BY`/agregatami w `SELECT` → `ERR`, ale
  **`count(DISTINCT x)` i `sum(DISTINCT x)` działają** (także przy `GROUP BY`):
  zbiór „już widzianych wartości” jest kluczowany parą (grupa, wartość), więc nie
  trzeba wymuszać jednej ścieżki grupowania. Limit 524288 par — powyżej jawne `ERR`.
  `min/max/avg` z `DISTINCT` to to samo co bez `DISTINCT` (jak w `sqlite3`), więc
  `DISTINCT` jest tam ignorowany. `count(DISTINCT *)` → `ERR`.
- **`IN`**: do 16 literałów, każdy może być innego typu; porównanie tekstu po całej
  wartości, `BLOB` nie równa się literałowi tekstowemu. `NULL` nie przechodzi
  (`IN` ani `NOT IN`), jak w SQL. Indeks nie jest używany.
- **`LIKE`**: pełny wzorzec — `%` (dowolny ciąg, także pusty) i `_` (dokładnie
  jeden **bajt**) w dowolnym miejscu, także kilka `%` i cofanie się do ostatniego
  `%` (matcher zachłanny z nawrotem). ASCII bez rozróżniania wielkości liter (jak
  `sqlite3`); `_` liczy **bajty**, a `sqlite3` liczy **znaki UTF-8** — dla wzorca
  ze `_` i tekstu złożonego z samych znaków ASCII wynik jest ten sam, dla
  wielobajtowych różni się. `ESCAPE` nieobsługiwany. `LIKE` działa na `TEXT`;
  `BLOB` nie pasuje. Wzorce **nie korzystają z indeksu** — `idx_bounds` obsługuje
  tylko klucze całkowite, więc `LIKE` zawsze idzie przez `row_matches` (sekwencyjnie
  albo po zakresie z innych warunków).
- **`BETWEEN a AND b`**: to `>= a AND <= b` na tym samym typie literału co kolumna
  (liczby i tekst); zajmuje **dwa** wpisy warunku. `WHERE … AND kol BETWEEN a AND b`
  działa. `NOT BETWEEN` to JEDEN warunek z alternatywą w środku (`x < lo` albo
  `x > hi`), więc też działa — trzymamy go jako parę wpisów warunku (op 12 i 13),
  a `row_matches` ocenia obie granice przy jednym porównaniu. `LIKE … ESCAPE 'c'`
  działa dla `ESCAPE` o długości **dokładnie jednego znaku** (dłuższy → `ERR`):
  znak po `ESCAPE` traci znaczenie wieloznaku (`'!%'` z `ESCAPE '!'` to literalny `%`).
- **`HAVING`**: warunki tylko na agregatach (`count(*)`, `count(kol)`, `sum`, `min`,
  `max`, `avg`) i tylko z literałem liczbowym; agregat może nie być w `SELECT`
  (parser dopisuje ukryty wpis). Wyrażenia (`sum(n)/2 > 0`) i literały tekstowe →
  jawne `ERR`. `NULL` z pustej grupy nie spełnia warunku. `LIMIT/OFFSET` liczą się
  po odsianiu grup.
- **`min`/`max` na kolumnie tekstowej (i BLOB)**: porządek wartości jak w SQLite —
  liczba < `TEXT` < `BLOB`, teksty i BLOB-y porównywane bajt po bajcie po **całej**
  wartości; wynik wypisywany w całości. Wartość trzymana w buforze 16 kB na wpis
  projekcji (dłuższa → jawne `ERR`, kod 48). `sum`/`avg` na tekście nadal **jawne
  `ERR`** (liczyłyby 0), `count(kol)` działa. `min(cat)` w `HAVING` → jawne `ERR`
  (kod 49), bo `HAVING` porównuje agregat z liczbą.
- **`ORDER BY <numer>`**: numer pozycji w projekcji (`ORDER BY 2 DESC`), jak
  w `sqlite3`; przy `SELECT *` numer oznacza kolumnę tabeli. Numer spoza projekcji
  → jawne `ERR`.
- **`ORDER BY <agregat>`**: `ORDER BY count(*) DESC`, `ORDER BY sum(n)`, … —
  porządek **grup** po wartości agregatu (agregat nie musi być w `SELECT`, wtedy
  dopisujemy ukryty wpis). Realizacja: w tablicy mieszającej grupy są zbierane
  ponownie z kluczem = wartość agregatu (`agg_sort_key`), więc `LIMIT/OFFSET`
  i `HAVING` działają jak zwykle. Ograniczenia (jawne `ERR`): agregat spoza limitu
  4 na zapytanie, wariant sortujący (ponad 2048 grup albo `min/max` po tekście),
  `ORDER BY <agregat>` bez agregatu w `SELECT` (kod 51).
- **`LIMIT/OFFSET`**: `LIMIT n OFFSET m`, `LIMIT m, n` oraz `LIMIT` przy `GROUP BY`
  (liczy grupy); `LIMIT 0` → zero wierszy. **`LIMIT -1` = bez limitu** (jak w
  `sqlite3`), więc `LIMIT -1 OFFSET n` działa. `OFFSET` bez `LIMIT` nieobsługiwany.
  Zły argument (`LIMIT 'x'`) → `ERR LIMIT: oczekiwano liczby calkowitej`.
- **Kolejność klas wartości** w porównaniach: `NULL` < liczba < `TEXT` < `BLOB`.

## Plan dostępu (bez optymalizatora kosztowego SQLite)

1. `WHERE` po `rowid`/`id` z `=`, `>`, `>=` → **seek** w B-drzewie tabeli (Q7: 8 µs).
   Granica górna (`<`, `<=`, `=`) kończy skan.
2. `ORDER BY` po kolumnie z indeksem → **kolejność z indeksu, bez sortowania**:
   skan w przód dla `ASC`, **skan wstecz** dla `DESC`, przerwanie na `LIMIT` (Q5: 62 µs).
   Jeśli `SELECT` i `WHERE` używają tylko kolumny indeksu i `rowid`, wpis indeksu wystarcza
   za wiersz — **indeks pokrywający, zero seeków** (`_ix_cov`).
   Wyjątek: skan wstecz z górną granicą zakresu (`n < x`) wraca do skanu + sortowania.
3. `WHERE` po pierwszej kolumnie indeksu (`=`, `>`, `>=`) → **sonda**: przechodzimy wpisy
   indeksu bez czytania tabeli. Jeśli zakres kończy się w ≤ 2000 wpisach, idziemy indeksem
   (każdy wiersz = seek w tabeli ≈ 5 µs); większy zakres jest tańszy skanem sekwencyjnym
   (≈ 55 ns/wiersz). W tej ścieżce kolejność z indeksu jest normalizowana sortowaniem.
4. Reszta → skan sekwencyjny; `ORDER BY` + `LIMIT` → **kopiec top-N** o rozmiarze `LIMIT`,
   `ORDER BY` po tekście → porównywanie bajtów w pliku (porządek leksykograficzny).
5. Pełne sortowanie (bez `LIMIT`): **quicksort** z medianą z trzech i sortowaniem
   przez wstawianie dla ogonów ≤12 wpisów; rekurencja idzie w mniejszą połowę, więc
   głębokość stosu to O(log n). 200 tys. wierszy: 0,30 s (liczby), 0,37 s (tekst).

## Czego NIE ma (po etapie 10)

- `JOIN`, podzapytania, `UNION`, wyrażenia arytmetyczne w `WHERE`/projekcji,
  funkcje skalarne (`upper`, `lower`, `substr`, …);
- wyrażenia w `HAVING` (`sum(n) / 2223 > 0`), literały tekstowe w `HAVING`,
  `sum`/`avg` po tekście, `min/max` po tekście w `HAVING` → jawne `ERR`;
- `ORDER BY` po **wielu** kolumnach (`ORDER BY a, b`), `ORDER BY <agregat>`
  w wariancie sortującym (`GROUP BY` z `min/max` po tekście albo >2048 grup);
- `ORDER BY` po wielu kolumnach, `ORDER BY` po agregacie;
- **rekordy większe niż strona**: czytane są w całości (część w komórce + łańcuch stron
  overflow) do **256 kB** — dłuższy rekord to `ERR` (`rec_too_big`). BLOB jest zwracany
  jako dane. **Zapis** takich rekordów nie jest obsługiwany: `INSERT`/`UPDATE` tworzą
  tylko rekordy mieszczące się w komórce strony, a literał dłuższy niż ~4000 B (bo tyle
  mieści się w buforze instrukcji) to jawna odmowa;
- **kolumny typu powinowatego** (`REAL` zapisany jako int itd.) — używamy typów serial,
  a nie powinowatości SQLite, więc np. `sum` kolumny mieszanej może się różnić od `sqlite3`;
- sortowanie tekstu: **poprawne leksykograficznie** (bajt po bajcie po CAŁEJ wartości,
  jak `memcmp`), ale bez kolacji SQLite (`NOCASE`, `RTRIM`) i bez `ORDER BY` po wielu
  kolumnach; remisy kluczy rozstrzyga rowid **z tą samą flagą kierunku co klucz**
  (przy `DESC` większy rowid pierwszy — tak jak `sqlite3`; w `DISTINCT` + `ORDER BY` sqlite3
  rozstrzyga je wartościami pozostałych kolumn), więc wynik jest powtarzalny;
- `DISTINCT` w agregacie jest rozstrzygany **odciskiem 128-bit** pary (grupa, wartość),
  nie porównaniem bajt w bajt: kolizja teoretycznie możliwa (praktycznie 2^-128);
- `min`/`max` na tekście dłuższym niż **16 kB** → jawne `ERR` (kod 48);
- zapis: `INSERT`/`UPDATE`/`DELETE` z dziennikiem rollback i atomowym commitem (etap 5);
  jawne odmowy przy otwarciu bazy do zapisu: WAL, `UNIQUE`, `CHECK`, `FOREIGN KEY`,
  `COLLATE`, `AUTOINCREMENT`, dodatkowe indeksy, triggery, `WITHOUT ROWID`
  (`make check-refuse`). Zakres i braki: [ZAPIS.md](ZAPIS.md).
