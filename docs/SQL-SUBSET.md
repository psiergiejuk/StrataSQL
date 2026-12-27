# Zakres SQL i ograniczenia

StrataSQL nie jest pełnym SQLite — to świadomie wąski, ale prawdziwy podzbiór,
w którym każda konstrukcja jest zweryfikowana porównaniem z `sqlite3` (`make check`).

## Gramatyka

```
SELECT <projekcja>
FROM   <tabela>
[ WHERE   <warunek> [AND <warunek> ...] ]
[ GROUP BY <kolumna> ]
[ ORDER BY <kolumna> [ASC|DESC] ]
[ LIMIT   <n> ]

<projekcja> ::= * | <element>[, <element> ...]
<element>   ::= <kolumna> | rowid | <agregat>
<agregat>   ::= count(*) | count(<kolumna>) | sum(<kolumna>) | min(<kolumna>)
              | max(<kolumna>) | avg(<kolumna>)
<warunek>   ::= <kolumna> {= != < <= > >=} <literał>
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

## Czego NIE ma (etap 4)

- `JOIN`, `DISTINCT`, podzapytania, `UNION`, `HAVING`, wyrażenia arytmetyczne w `WHERE`/projekcji,
  funkcje skalarne (poza agregatami), `LIKE`, `IN`, `BETWEEN`;
- `ORDER BY` po wielu kolumnach, `ORDER BY` po agregacie;
- **overflow pages** — rekord większy niż strona (długie `TEXT`/`BLOB`) nie jest obsługiwany;
  BLOB nie jest zwracany jako dane;
- **kolumny typu powinowatego** (`REAL` zapisany jako int itd.) — używamy typów serial,
  a nie powinowatości SQLite, więc np. `sum` kolumny mieszanej może się różnić od `sqlite3`;
- sortowanie tekstu: **poprawne leksykograficznie** (bajt po bajcie, jak `memcmp`), ale bez
  kolacji SQLite (`NOCASE`, `RTRIM`) i bez `ORDER BY` po wielu kolumnach; remisy zachowują
  dowolną kolejność (SQLite też jej nie gwarantuje);
- `ORDER BY` po kolumnie tekstowej **w `GROUP BY`**: klucz grupy to FNV-1a — grupowanie jest
  poprawne (ten sam tekst = ta sama grupa), kolejność grup jest ustalona, ale nie leksykograficzna;
- zapis: **read-only** na dziś. `INSERT`/`UPDATE`/`DELETE` są w planie etapu 5 —
  zakres, brakujące elementy i kolejność: [ZAPIS.md](ZAPIS.md).
