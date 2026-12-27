# Zapis jak w SQLite — audyt: co jest, czego brakuje

Dokument roboczy do etapu 5. Odpowiada na dwa pytania: **co już mamy** (w StrataSQL i w STRATA)
oraz **co trzeba dopisać**, żeby `INSERT`/`UPDATE`/`DELETE` działały jak w SQLite — czyli
z atomowością, trwałością i plikiem, który `sqlite3` otwiera bez zastrzeżeń.

Stan na 2026-12-20. Czytnik: `db.core` 128 fn, `sql.core` 190 fn, 18/18 zapytań zgodnych.

---

## 1. Co już jest w czytniku i co z tego da się użyć przy zapisie

| warstwa | mamy | użyteczne przy zapisie |
|---|---|---|
| nagłówek pliku | rozmiar strony, liczba stron, kodowanie | tak, ale czytamy 3 pola z 20 — reszta (liczniki, freelist, schema cookie) do dopisania |
| `sqlite_master` (strona 1) | kursor po tabeli, schemat z `CREATE TABLE`, alias PK, typy zadeklarowane | tak — INSERT musi dopisać/zmienić wiersz schematu |
| strony B-drzewa | liść `0x0D`, wnętrze `0x05`, nagłówki, tablice komórek, prawy potomek | tak — ale tylko **odczyt**; enkodery i zapis strony do napisania |
| B-drzewo indeksu | `0x0A`/`0x02`, kursor in-order **w przód i wstecz**, wpisy stron wnętrza | tak — potrzebne do sprawdzania `UNIQUE` i do utrzymania indeksu |
| varinty | dekodowanie (`rd_varint`) | trzeba **enkoder** (`wr_varint`) |
| serial types | dekodowanie typów 0–9, 12+ (`ser_size`, `col_*`) | trzeba **enkoder** z doborem najmniejszego typu (1/2/3/4/5/6, 7, 13+) |
| rekordy | dekodowanie nagłówka + ciała (`decode_record`) | trzeba **enkoder** rekordu |
| wyszukiwanie | `cur_seek` po rowid, kursor indeksu, indeks pokrywający | tak — to jest „znajdź stronę, w której trzeba zmienić komórkę" |
| sortowanie, klucze | heapsort, klucze totalne, tekst leksykograficznie | tak — INSERT do indeksu w środku drzewa bez sortowania się nie obejdzie, ale przy `CREATE INDEX` tak |
| tekst w pliku | `col_text_raw` (wskaźnik do `mmap`, bez kopii) | tak — zerowa kopia przy budowie komórek |

**Wniosek:** cała *wiedza o formacie* jest po stronie odczytu. Zapis to lustro: te same struktury,
tylko z enkoderami, edycją stron i transakcją. Nic nie trzeba odkrywać od nowa — trzeba dopisać.

---

## 2. Co daje STRATA (sprawdzone w `std/sys.core`, `std/fs.core`, `std/file.core`)

| potrzebne | w STRATA | uwaga |
|---|---|---|
| otwarcie pliku do zapisu | `sys.open(path, flags, mode)` | flagi O_RDWR/O_CREAT przekazujemy sami |
| zapis losowy | `sys.pwrite64(fd, buf, n, off)` | do dziennika i do zapisu stron poza `mmap` |
| rozrost/skurczenie pliku | `sys.ftruncate(fd, len)` | konieczne przy nowych stronach |
| mapowanie | `sys.mmap(addr, len, prot, flags, fd, off)`, `sys.munmap` | czytnik używa `prot=1, flags=2` (PROT_READ, MAP_PRIVATE); zapis wymaga `prot=3, flags=1` (MAP_SHARED) |
| blokady | `sys.fcntl(fd, cmd, arg)` | jest — da się zrobić protokół SHARED/RESERVED/EXCLUSIVE jak w SQLite |
| usuwanie pliku | `sys.unlink(path)` | do sprzątania dziennika |
| rozmiar pliku | `sys.lseek(fd, 0, SEEK_END)`, `std.file.file_size` | jest |
| zapis całego bufora | `std.file.write_text`, compiler built-in `file_write` | wygodne, ale bez offsetu |
| **`fsync` / `fdatasync` / `msync` / `pread64`** | **są od 9f9e280** (commit „fix", +39 linii w `std/sys.core`) | zweryfikowane: `make check-sys` 8/8 na wersji z repo |

Czyli **technicznie zapis jest wykonalny bez libc**. Jedyna zmiana w warstwie systemowej STRATA
to patch dodający cztery wywołania — bez niego każdy, kto pisze pliki, musiałby deklarować surowe
syscalle u siebie.

### Syscalle trwałości — wdrożone upstream (9f9e280), w repo jako weryfikacja

Patch `strata-std-syscalls-durability-2026-12-20.patch` został **przyjęty do STRATA**
(commit `9f9e280`, +39 linii w `std/sys.core`), więc nie trzymamy go już w `patches/` —
została tylko kontrola `make check-sys`, która sprawdza, że te wywołania naprawdę działają
na wersji z repo. Zakres:

| funkcja | nr | po co |
|---|---|---|
| `pread64(fd, buf, n, off)` | 17 | odczyt z offsetu bez ruszania pozycji pliku (odtwarzanie dziennika, sprawdzanie stron) |
| `msync(addr, len, flags)` | 26 | zrzut stron `mmap` na dysk przed commitem (`MS_SYNC=4`) |
| `fsync(fd)` | 74 | trwałość dziennika **przed** modyfikacją stron |
| `fdatasync(fd)` | 75 | to samo bez metadanych, gdy wystarczy |

Wszystkie w istniejącej konwencji pliku (`@target(linux) @arch(x86_64) core1 fn … rax = NR; syscall`),
4-argumentowe przekazują czwarty argument przez `r10` (jak `pwrite64`). Numery są x86-64 —
dla aarch64 Linux są inne (17→67, 26→227, 74→82, 75→83), więc patch tego nie udaje.

**Weryfikacja:** `make check-sys` (`core/syscall_check.core`) — 8/8: `pwrite64` 4096 B, `fsync`,
`pread64` z porównaniem bajtów, `ftruncate`, `mmap(PROT_WRITE|MAP_SHARED)`, zapis bajtu przez
mapowanie, `msync`, `fdatasync`, `munmap` i kontrola, że bajt **przeżył** (odczyt przez `pread64`,
nie z mapowania).

---

## 3. Czego brakuje — sześć warstw

### A. Dostęp do pliku RW
- `open_rw`: `mmap(PROT_READ|PROT_WRITE, MAP_SHARED)` + zapamiętanie rozmiaru i liczby stron.
- rozrost pliku w trakcie transakcji: `ftruncate` + **remap** (`mmap` po `munmap`), albo rezerwa
  miejsca na starcie transakcji i zwężenie pliku przy commicie. Rekomendacja: rezerwa + zwężenie
  (mniej remapów, wskaźniki `_base` nie uciekają w trakcie pracy).
- `msync(MS_SYNC)` przed commitem; `fsync` dziennika **przed** modyfikacją stron.

### B. Transakcje i trwałość
- **dziennik rollback** (`-journal`, tryb `DELETE` jak domyślny w SQLite): przed pierwszą zmianą
  strony zapisujemy jej **stary** obraz do dziennika; commit = `msync` + usunięcie dziennika;
  rollback = odtworzenie stron z dziennika.
- **odtwarzanie po awarii**: przy otwarciu, jeśli istnieje `-journal`, trzeba go przewinąć
  (rollback) — inaczej „zapis jak w SQLite" nieprawda.
- **licznik zmian w nagłówku** (offset 24) + `version-valid-for` (92) — muszą się zgadzać,
  inaczej `sqlite3` uzna plik za podejrzany.
- `BEGIN`/`COMMIT`/`ROLLBACK` w SQL-u (dziś parser ich nie zna).
- **blokady**: minimalnie `fcntl` EXCLUSIVE na czas zapisu; pełny protokół (SHARED/RESERVED/PENDING)
  dopiero gdy chcemy czytać równolegle z cudzym procesem.
- **WAL: nie robimy.** Inny format pliku (`-wal`, `-shm`, ramki, salt, checkpointy) — to osobny
  projekt. Jeśli plik ma w nagłówku `write_version = 2`, **odmawiamy zapisu** z czytelnym błędem.

### C. Edycja strony
- **enkoder varintów** i **serial types** (dobór najmniejszego typu; REAL tylko gdy potrzebny;
  TEXT jako 13+2n).
- **enkoder rekordu**: nagłówek z typami + ciało; kolejność kolumn, `NULL` dla aliasu PK.
- **komórki**: liść tabeli (`varint len + varint rowid + payload`), wnętrze tabeli
  (`4 B child + varint rowid`), liść indeksu (`varint len + payload(+rowid w payloadzie)`),
  wnętrze indeksu (`4 B child + varint len + payload`).
- **zapis strony**: nagłówek (typ, `first freeblock = 0`, liczba komórek, `cell content area`,
  `fragmented free bytes = 0`), tablica wskaźników, treść od końca strony.
  **Decyzja: przebudowujemy całą stronę** przy każdej zmianie — komórki kopiujemy jako bajty,
  więc nie ma ryzyka złego re-enkodowania, a wolne bloki i fragmentacja nigdy nie powstają.
  Koszt: więcej pracy na stronę (nieistotne przy naszych rozmiarach).
- **wolne miejsce**: funkcja licząca, czy komórka się zmieści (z uwzględnieniem 2 B wskaźnika).

### D. B-drzewo
- **INSERT do liścia** + **podział liścia** (połowa komórek do nowej strony), propagacja
  separatora w górę, możliwy podział stron wnętrza i **nowy korzeń** (drzewo rośnie o poziom).
- **rowid = max + 1** (bez `AUTOINCREMENT`; z `AUTOINCREMENT` trzeba czytać `sqlite_sequence`,
  więc na start: odmowa).
- **utrzymanie indeksów** przy DML: wstawienie wpisu (klucz + rowid) w środek B-drzewa indeksu,
  z podziałami po drodze — to najtrudniejsza część etapu.
- **DELETE**: usunięcie komórki, poprawienie **separatora w rodzicu** (w B-drzewie tabeli klucz
  strony wnętrza to maksymalny rowid lewego poddrzewa), obsługa pustej strony.
- **scalanie stron / freelist**: na start **nie** — puste liście zostają w drzewie. Do sprawdzenia
  eksperymentalnie, czy `PRAGMA integrity_check` to akceptuje w naszym układzie (test 5.3).

### E. Nagłówek pliku i freelist
Czytamy 3 pola, zapis wymaga pilnowania reszty:

| offset | pole | co robimy |
|---|---|---|
| 24 | change counter | +1 przy każdym commicie |
| 28 | liczba stron | aktualizacja przy nowych stronach |
| 32 / 36 | freelist trunk / count | 0 dopóki nie robimy scalania |
| 40 | schema cookie | +1 przy każdej zmianie schematu |
| 44 | schema format | zostaje 4 |
| 52 | largest root btree | 0 = `auto_vacuum` off → **jeśli ≠ 0, odmawiamy zapisu** |
| 92 | version-valid-for | = change counter |
| 96 | sqlite version number | zostawiamy oryginał |

### F. Semantyka SQL / DML
- `INSERT INTO t VALUES (...)`, `INSERT INTO t (a,b) VALUES (...)`, `UPDATE t SET a = … WHERE …`,
  `DELETE FROM t WHERE …` w parserze i wykonaniu.
- wartości: liczby, tekst, `NULL`; konwersja do typu kolumny — **decyzja: używamy powinowatości
  tylko dla `INTEGER`/`REAL`/`TEXT` zadeklarowanych w schemacie, resztę zapisujemy „jak leci"**.
- `UNIQUE`/`PRIMARY KEY` — sprawdzamy przez indeks (mamy kursor), `NOT NULL` — prosto;
  pozostałe ograniczenia (`CHECK`, `FOREIGN KEY`, `COLLATE`) → **jawna odmowa**.
- **overflow pages** (rekord większy niż strona): dziś ani czytnik, ani zapis tego nie obsługuje →
  `INSERT` z za dużym rekordem **odrzucamy z błędem**, a nie cicho psujemy plik.
- `PRAGMA integrity_check` **własną implementacją** (sprawdzenie nagłówków, komórek, kluczy,
  zgodności indeksu z tabelą) — bo to nasz główny test i nie chcemy zależeć wyłącznie od `sqlite3`.

---

## 4. Konkretnie o naszym pliku (`build/bench.db`)

```
page_size=4096   write_version=1 read_version=1   → dziennik rollback (nie WAL) ✓
reserved_space=0 B/stronę                          → 4096 B na dane na stronie
change_counter=4  page_count=1847  version_valid_for=4
freelist_trunk=0  freelist_count=0                 → brak wolnych stron
schema_cookie=3   schema_format=4   text_encoding=1 (UTF-8)
largest_root_btree=0                               → auto_vacuum WYŁĄCZONY ✓
sqlite_version=3046001
```

Czyli nasza baza nie wymusza WAL, auto-vacuum ani miejsca rezerwowanego — ale kod **musi te
przypadki wykrywać i odmawiać**, bo użytkownik poda kiedyś inną bazę.

---

## 5. Decyzje projektowe (i dlaczego tak)

| # | decyzja | uzasadnienie |
|---|---|---|
| 1 | dziennik rollback `-journal`, tryb `DELETE` | najprostszy poprawny; WAL to osobny projekt |
| 2 | zapis przez `mmap` RW, rezerwa stron na start transakcji | czytnik już trzyma `_base`; mniej remapów |
| 3 | przebudowa całej strony przy każdej zmianie | brak wolnych bloków i fragmentacji, zero ryzyka złego re-enkodowania komórek |
| 4 | brak scalania stron na start (puste liście zostają) | mniej kodu; sprawdzamy `integrity_check`, czy akceptuje |
| 5 | `AUTOINCREMENT`, `CHECK`, `FOREIGN KEY`, `COLLATE`, overflow → jawna odmowa | lepiej odmówić niż po cichu zepsuć plik |
| 6 | blokada `fcntl` EXCLUSIVE na czas zapisu | nie udajemy pełnego protokołu SQLite, ale nie pozwalamy pisać dwóm procesom |
| 7 | zawsze pracujemy na **kopii** bazy w testach | najgorszy scenariusz to „zepsuty plik testowy" |

---

## 6. Plan etapu 5 — kolejność i kryteria odbioru

Każdy podetap kończy się twardym testem; bez zielonego testu nie idziemy dalej.

| etap | zakres | kryterium odbioru |
|---|---|---|
| **5.0** ✅ | `core/pgtest.core`: przepisanie **każdej** strony kopii w formie kanonicznej (defragmentacja, bez zmiany treści) | **zrobione** — `make check-page`: `integrity_check` ok, `.dump` identyczny, idempotencja, 35,1 ms na 1847 stron |
| **5.1** ✅ | `open_rw`, dziennik, `begin/commit/rollback`, `fsync`/`msync`, odtwarzanie dziennika przy otwarciu | **zrobione** — `make check-tx`: rollback bajt w bajt, commit → licznik zmian +1, obustronna zgodność dziennika z `sqlite3` (nasz dziennik odtwarza sqlite3 i odwrotnie, 1260 stron), podarta strona i ucięty dziennik |
| **5.2** ✅ | `INSERT` (dopisywanie do tabeli: liść, podział, propagacja, nowy korzeń) + **utrzymanie indeksu** | **zrobione** — `make check-ins`: 5 000 wierszy, `integrity_check` ok, `count`/`sum(n)`/`cat21` zgodne, każdy wiersz co do wartości, indeks w planie, awaria między `flush` a `commit` odtwarzana przez nas i przez `sqlite3` (plik bajt w bajt) |
| **5.3** ✅ | `DELETE` (usuwanie komórek, separatory, puste strony), `UPDATE` (usuń+wstaw) | **zrobione** — `make check-del`: INSERT 5000 → DELETE 5000 wraca do sum oryginału, freelist 62 strony i ponowne użycie (page_count bez zmian), UPDATE z aktualizacją indeksu, awaria w trakcie DELETE odtwarzana bajt w bajt |
| **5.4** ✅ | SQL: `INSERT/UPDATE/DELETE`, `BEGIN/COMMIT/ROLLBACK`, `PRAGMA integrity_check` własny | **zrobione** — `make check-dml` (27 kontroli): `.dump` po scenariuszu DML identyczny z `sqlite3`, indeks kompletny, 10 pasm × 3000 `UPDATE` bez błędu, `ROLLBACK` bajt w bajt, `INSERT`/`DELETE`/`UPDATE` z tego samego stanu co `sqlite3`; 191k `UPDATE` + 20k `DELETE` → `179684 \| 98047258` jak w `sqlite3` |
| **5.5** | `UNIQUE`, wielokolumnowe indeksy, `freelist` i scalanie stron, `AUTOINCREMENT` | `integrity_check` + test na dwóch niezależnych plikach |

**Zasada bezpieczeństwa:** żaden test nie dotyka `build/bench.db` — zawsze `cp` do `/tmp` i praca
na kopii; po teście `sha256` oryginału musi być niezmieniony.

---

## 7. Ryzyka (jawne)

1. **Separatory w stronach wnętrza** przy `DELETE` — najłatwiej o drzewo, które „wygląda dobrze",
   a `integrity_check` je odrzuca. Dlatego etap 5.3 ma osobny test.
2. **Indeksy** — jeśli nie zaktualizujemy indeksu przy `INSERT`, `sqlite3` zwróci błędne wyniki
   z `WHERE n = …` (i zgłosi to w `integrity_check` jako brak wpisu). To test 5.2.
3. **Rozmiar rekordu** — rekord > progu lokalnego wymaga stron overflow; my tego nie robimy,
   więc granica musi być **sprawdzana przed zapisem** i zgłaszana jako błąd.
4. **Crash w trakcie** — bez `fsync` dziennika plik może zostać w stanie „w połowie"; dlatego
   kolejność: dziennik → `fsync` → strony → `msync` → usuń dziennik.
5. **Współbieżność** — bez pełnego protokołu blokad nie można czytać cudzym procesem w trakcie
   naszego zapisu; dokumentujemy to i blokujemy plik na czas transakcji.
