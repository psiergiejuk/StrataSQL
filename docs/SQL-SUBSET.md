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
[ ORDER BY <kolumna> [ASC|DESC] ]
[ LIMIT   <n> [OFFSET <m>] | LIMIT <m>, <n> ]

<projekcja> ::= * | <element>[, <element> ...]
<element>   ::= <kolumna> | rowid | <agregat>
<agregat>   ::= count(*) | count(<kolumna>) | sum(<kolumna>) | min(<kolumna>)
              | max(<kolumna>) | avg(<kolumna>)
<warunek>   ::= <kolumna> {= != < <= > >=} <literał>
              | <kolumna> IS [NOT] NULL
              | <kolumna> [NOT] IN ( <literał> [, <literał> ...] )
              | <kolumna> [NOT] LIKE 'prefiks%'
<literał>   ::= liczba całkowita | liczba zmiennoprzecinkowa | 'tekst'
```

## Semantyka i decyzje

- **`id` = `rowid`**: kolumna z `INTEGER PRIMARY KEY` jest aliasem rowidu (w rekordzie leży
  NULL), więc `WHERE id >= x` korzysta z seeku, a projekcja pokazuje wartość rowidu.
- **`GROUP BY`**: obsługiwany z agregatami; kolumny w projekcji muszą być kolumną grupową
  (inaczej `ERR`). Realizacja: **tablica mieszająca** w jednym przebiegu (do 4 agregatów
  i 2048 grup); powyżej tego wariant zapasowy: sort po kluczu grupy + agregacja grupa po grupie.
  Kolejność grup w wyniku jest ustalona (po kluczu), ale nie ma `ORDER BY` po agregacie.
- **Mieszanie kolumn i agregatów bez `GROUP BY`** → `ERR` (zamiast cichego zwrotu bzdur).
- **Nieznana kolumna / tabela** → `ERR` (jak `sqlite3`).
- **`NULL`**: pomijany w `count(kol)`, `sum`, `min`, `max`, `avg` (jak w SQL).
- **Formatowanie liczb**: 6 miejsc po przecinku z zaokrągleniem (jak domyślny output `sqlite3`).
- **`DISTINCT`**: zbiór sygnatur 128-bit (dwa skróty) po typach i wartościach
  rzutowanych kolumn; `DISTINCT` nie wymusza sortowania (kolejność jak `ORDER BY`
  albo skan). Różnica typów `1` vs `1.0` daje różne sygnatury — w `sqlite3` to ta
  sama wartość. `DISTINCT` z agregatami/`GROUP BY` → `ERR`.
- **`IN`**: do 16 literałów, każdy może być innego typu; porównanie tekstu po całej
  wartości, `BLOB` nie równa się literałowi tekstowemu. `NULL` nie przechodzi
  (`IN` ani `NOT IN`), jak w SQL. Indeks nie jest używany.
- **`LIKE`**: tylko wzorzec `prefiks%` albo dokładny tekst; `_` i `%` w środku →
  jawne `ERR`. ASCII bez rozróżniania wielkości liter (jak `sqlite3`). `LIKE`
  działa na `TEXT`; `BLOB` nie pasuje. Wieloznaki nie korzystają z indeksu.
- **`HAVING`**: warunki tylko na agregatach (`count(*)`, `count(kol)`, `sum`, `min`,
  `max`, `avg`) i tylko z literałem liczbowym; agregat może nie być w `SELECT`
  (parser dopisuje ukryty wpis). Wyrażenia (`sum(n)/2 > 0`) i literały tekstowe →
  jawne `ERR`. `NULL` z pustej grupy nie spełnia warunku. `LIMIT/OFFSET` liczą się
  po odsianiu grup.
- **Agregaty `sum`/`min`/`max`/`avg` na kolumnie tekstowej** → jawne `ERR`
  (liczylibyśmy 0 zamiast wartości); `count(kol)` działa.
- **`LIMIT/OFFSET`**: `LIMIT n OFFSET m`, `LIMIT m, n` oraz `LIMIT` przy `GROUP BY`
  (liczy grupy); `LIMIT 0` → zero wierszy. `OFFSET` bez `LIMIT` nieobsługiwany
  (`LIMIT -1 OFFSET n` też nie — parser nie zna znaku minusa w `LIMIT`).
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

## Czego NIE ma (po etapie 6)

- `JOIN`, `DISTINCT`, podzapytania, `UNION`, `HAVING`, wyrażenia arytmetyczne w `WHERE`/projekcji,
  funkcje skalarne (poza agregatami), `LIKE`, `IN`, `BETWEEN`;
- `LIKE` z `_`/`%` w środku wzorca, wyrażenia w `HAVING`, `LIMIT -1` → jawne `ERR`;
- `ORDER BY` po wielu kolumnach, `ORDER BY` po agregacie;
- **rekordy większe niż strona**: czytane są w całości (część w komórce + łańcuch stron
  overflow) do **256 kB** — dłuższy rekord to `ERR` (`rec_too_big`). BLOB jest zwracany
  jako dane. **Zapis** takich rekordów nie jest obsługiwany: `INSERT`/`UPDATE` tworzą
  tylko rekordy mieszczące się w komórce strony, a literał dłuższy niż ~4000 B (bo tyle
  mieści się w buforze instrukcji) to jawna odmowa;
- **porządek `BLOB` vs `TEXT`** w `ORDER BY`: w porównaniach `WHERE` klasa `BLOB`
  jest już respektowana (BLOB > TEXT), ale **klucz sortowania** nadal traktuje BLOB
  jak tekst (potrzebny klucz z klasą wartości);
- **kolumny typu powinowatego** (`REAL` zapisany jako int itd.) — używamy typów serial,
  a nie powinowatości SQLite, więc np. `sum` kolumny mieszanej może się różnić od `sqlite3`;
- sortowanie tekstu: **poprawne leksykograficznie** (bajt po bajcie po CAŁEJ wartości,
  jak `memcmp`), ale bez kolacji SQLite (`NOCASE`, `RTRIM`) i bez `ORDER BY` po wielu
  kolumnach; remisy kluczy rozstrzyga rowid rosnąco (w `DISTINCT` + `ORDER BY` sqlite3
  rozstrzyga je wartościami pozostałych kolumn), więc wynik jest powtarzalny;
- `ORDER BY` po kolumnie tekstowej **w `GROUP BY`**: klucz grupy to FNV-1a — grupowanie jest
  poprawne (ten sam tekst = ta sama grupa), kolejność grup jest ustalona, ale nie leksykograficzna;
- zapis: `INSERT`/`UPDATE`/`DELETE` z dziennikiem rollback i atomowym commitem (etap 5);
  jawne odmowy przy otwarciu bazy do zapisu: WAL, `UNIQUE`, `CHECK`, `FOREIGN KEY`,
  `COLLATE`, `AUTOINCREMENT`, dodatkowe indeksy, triggery, `WITHOUT ROWID`
  (`make check-refuse`). Zakres i braki: [ZAPIS.md](ZAPIS.md).
