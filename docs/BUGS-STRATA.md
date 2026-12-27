# Błędy STRATA znalezione przy czytniku SQLite (v0.9.98, `92d1764`)

Trzy sprawy: dwa błędy kompilatora i jeden błąd mojego testu (dla porządku) — plus lista
pułapki języka na końcu, które kosztowały najwięcej czasu przy etapie 4a.

---

## 1. `[N]f64` — odczyt elementu traktowany jak liczba całkowita  ✅ NAPRAWIONE

**Patch:** `../strata-f64-array-fix-2026-12-20.patch` (126 linii, 6 plików).
**Reproduktory w repo:** `core/repro_f64_array.core`, `core/repro_f64_acc.core` (`make repro`).

Tablica `var a: [N]f64` jest w kompilatorze rejestrowana jako `buf` z `elem = 8`
(`32_decls.core`), a ścieżka odczytu elementu 8-bajtowego emitowała `mov rax, [rcx + rax*8]`
bez ustawienia `g_expr_is_f64`. W efekcie bit-wzorzec IEEE-754 (np. `1.5` =
`4609434218613702656`) był dalej traktowany jako liczba całkowita i przy pierwszej
operacji zmiennoprzecinkowej kompilator wstawiał `cvtsi2sd` na tych bitach
(≈ 4,6 × 10¹⁸) — wynikiem były śmieci/NaN, a `i64(...)` dawało `INT64_MIN`.

```strata
var fa: [4]f64
fa[0] = 1.5
print("{i64(fa[0] * 100.0)}")     # przed: -9223372036854775808, po: 150
g[3] = g[3] + 0.25                # akumulator w pętli: przed: śmieci, po: poprawnie
```

**Naprawa:** nowe pole `bufs.is_f64`, ustawiane przy deklaracji `var a: [N]f64`;
flaga `g_expr_is_f64` jest podnoszona we wszystkich trzech ścieżkach odczytu
(stały indeks w `.bss`, indeks w promowanym rejestrze, ścieżka ogólna), a zapis
konwertuje całkowitoliczbowe RHS przez `cvtsi2sd` (`emit_buf_store_f64_coerce`).

**Weryfikacja:** `strata test --all` → **395/395 testów, 112 plików, 0 błędów**;
kompilator doszedł do fixed point w 2 etapach; 200 000-iteracyjny akumulator `f64`
daje dokładny wynik.

---

## 2. Lokalna zmienna w pętli `loop <wywołanie z innego modułu> == 1` jest niszczona ✅ NAPRAWIONE (`bf4ae00`)

**Naprawa:** `compiler/src/36_loop_opt.core`, `loop_reg_enter` skanował tylko
**ciało** pętli, a warunek wykonuje się przed *każdą* iteracją. Teraz skanuje też
`start_tok..end_tok` warunku i wyłącza promocję lokalnej do rejestru, gdy jest
w nim wywołanie nie-inline (albo `match/buf/table/print/fmt/os`/slicevar).
Regresja: `make repro` (`tools/check_repro.py`, `core/repro_loop_reg.core`)
oczekuje `10` / `30` / `100`. Po naprawie usunięto obejście `_probe_n`
z `core/sql.core`.

**Reproduktor w repo:** `core/index_cursor_check.core` (wymaga `db.core`, `make repro`).

```strata
fn count_local(iroot: i64) -> i64 {
    db.idx_open(iroot)
    n = 0
    loop db.idx_next() == 1 { n = n + 1 }     # 199 425 iteracji
    return n                                   # zwraca 4
}

fn count_global(iroot: i64) -> i64 {
    db.idx_open(iroot)
    g_n = 0
    loop db.idx_next() == 1 { g_n = g_n + 1 } # ta sama pętla, licznik globalny
    return g_n                                 # 199 425 ✓
}

fn hoisted(iroot: i64) -> i64 {
    ok = 1
    loop ok == 1 { ok = db.idx_next() ... }    # też działa ✓
}
```

**Objaw:** licznik lokalny (a także **parametr** używany w ciele pętli) traci wartość,
gdy w warunku pętli wywoływana jest funkcja z **innego modułu** — wynik końcowy to
szczątkowa wartość (4), jakby slot ramki był nadpisywany przez wywołanie.
Wersje z licznikiem globalnym albo z wywołaniem „wyniesionym" do zmiennej działają.
Minimalny przypadek z trywialnym helperem **nie reprodukuje** błędu (`repro3b-loop-ok.core`
daje poprawne 100/100/100) — potrzebna jest „cięższa" funkcja w drugim module
(`db.idx_next` ma pętle i woła kolejne funkcje), co sugeruje kolizję slotów ramki
między modułami (`g_var_base`).

**Obejście w kodzie:** liczniki stanu w pętlach z `db.*` trzymam jako **globalne**
(np. `_probe_n` w `sql.core`); tam, gdzie to możliwe, wynik wywołania ląduje w zmiennej
przed warunkiem.

---

## 3. Fałszywy alarm: „indeks ma 199 425 z 200 000 wpisów" ❌ NIE BYŁ BŁĘDEM

W B-drzewie **indeksu** komórki stron wnętrza (`0x02`) to **pełne wpisy** (klucz + rowid),
a nie kopie separatora jak w B-drzewie tabeli. Kursor, który czytał tylko liście, gubił
575 wpisów. Poprawny odczyt to przejście in-order: *poddrzewo(i), wpis(i), poddrzewo(i+1)*.
Po przepisaniu kursora (`idx_next` z ramkami stron) pełny przebieg daje
**200 000 wpisów i zero naruszeń kolejności** (teraz `make check-index`: 200 000 wpisów w przód i wstecz).

---

## 4. Pułapki języka, które kosztowały czas (nie błędy kompilatora)

Zapisane, bo każda z nich objawia się dopiero w działaniu, a nie w `strata check`:

- **`buf _x[N]` — `N` w BAJTACH, nie w elementach.** `buf _srt[8388608]` to 8 MB.
  Tablicę haszującą `4096 × 28 × 8 B` zadeklarowałem jako `buf _ht[114688]` i indeksowałem
  do 917 kB → **segfault bez komunikatu**. `strata check` i kompilacja przechodzą.
  Minimalny test: `buf`, zapis pod ostatni offset, `print` po drodze.
- **`print` nie interpoluje nazw globalnych z podkreśleniem**: `print("{_h_na}")` wypisuje
  literalnie `{_h_na}`. Zmienne lokalne interpolują się normalnie (`{ir}` → `3`).
  Do diagnozy globalnych lepiej użyć zmiennej lokalnej albo `wi()`.
- **`sys.slice_ptr(_buf[0..N])` w jednolinijkowej funkcji** (`fn f(i) -> i64 = …`) lepiej
  zastąpić wskaźnikiem w globalnej (`_hbase`), ustawianym raz — mniej niespodzianek
  i jedno wywołanie mniej na wiersz.
- **Skan wstecz B-drzewa indeksu** (mój błąd, nie kompilatora): po zejściu w skrajnie prawe
  dziecko numer komórki wynosi `nc`, czyli o jeden za dużo — emitowanie wpisu `ci` czyta
  wtedy komórkę spoza strony. Objawy: 200 004 wpisy zamiast 200 000 i klucze-śmieci.
  Teraz pilnuje tego `core/idx_scan_check.core` (`make check-index`).

---

## 5. Odkryte API, którego brakowało w notatkach

- Wbudowane `f64_bits(x)` / `f64_from_bits(b)` **istnieją** — type pun nie wymaga
  sztuczek z `[4]f64` ani `__mem_ld64` (są w `30_symbols_expr.core` i `80_arm64.core`).
- Nagłówek strony B-tree: liść ma **8** bajtów, wnętrze **12** (dodatkowe 4 B to prawy
  potomek) — tablica wskaźników komórek startuje odpowiednio od `+8` i `+12`.

---

## 3. Przypisanie `f64` do elementu `buf` jest cichym no-opem  🔴 OTWARTE

**Reproduktor:** `core/repro_buf_f64.core` (`make` go zbuduje; kod wyjścia 1 = błąd obecny).

```strata
buf _f8[4]              // 8 bajtów oglądanych jako f64 (idiom z core/db.core)
var _v: f64
_v = 1000.0
_f8[0] = _v             // ← wartość ginie, żadnego błędu ani ostrzeżenia
p = sys.slice_ptr(_f8[0..4])
print(__mem_ld8(p))     // 0, a powinno być 64 (0x40)
```

**Objaw:** osiem zer zamiast `64 143 64 0 0 0 0 0`. Odczyt działa (`return _f8[0]` w
`db.core` czyta `f64` poprawnie od etapu 1), więc asymetria jest szczególnie myląca:
kod, który *czyta* przez bufor, wygląda na sprawdzony, a *zapis* po cichu nic nie robi.

**Jak to wyszło:** etap 5.2, zapis kolumny `REAL` — wiersze wchodziły do bazy, `sqlite3`
je widział, ale `val` było zawsze `0.0`.

**Obejście w projekcie:** bity IEEE-754 liczone arytmetycznie (`f64_bits()` w `core/bt.core`)
— skalowanie przez potęgi dwójki jest dokładne, bo zmienia tylko wykładnik. Sprawdzone na
`1000.0`, `1.5`, `2.25`, `0.5`, `1.0` i `0.1` (to ostatnie daje `3f b9 99 99 99 99 99 9a`,
czyli pełną, niezaokrągloną mantysę).

---

## 6. Nadmiarowy `}` jest przyjmowany bez błędu — i daje crasującą binarkę  🔴 OTWARTE

**Reproduktor w repo:** `core/repro_braces.core`

```
$ strata build core/repro_braces.core -o /tmp/rb
warning: fn 'main' is declared but never called [...] [W1001]
$ echo $?
0
```

W pliku jest `fn main() { ... }` i **jeszcze jeden** `}` na końcu. Brakujący nawias
kompilator zgłasza poprawnie (`expected '}', got end of file`), nadmiarowy — nie.

**Jak to wyszło (etap 5.4).** Przy usuwaniu linii diagnostycznych z `core/sql.core`
filtr zjadł linię `loop i < _rn {` i zostawił osierocony `}`: **703 `{` na 704 `}`**
w module 2700 linii. Kompilator zbudował `sqlsh` bez ostrzeżenia, a program padał
SIGSEGV (kod 139) w losowym miejscu. Zostało to zdiagnozowane jako błąd *mojego*
filtra dopiero po porównaniu z kopią `core/sql.core` — czyli strata czasu, której
dałoby się uniknąć jednym komunikatem kompilatora.

**Zasada robocza:** po każdej automatycznej edycji `.core` liczyć bilans nawiasów
(`s.count("{") == s.count("}")`) i puszczać tani smoke-test (`build/probe`).

---

## 7. Blok `{ ... }` bez nagłówka zakłada własny zakres — i gubi zmienne z zewnątrz  ⚠️ PUŁAPKA

```
fn f() {
    x = 1
    {
        x = 2
    }
    print(x)      // error: undeclared variable 'x' [E2001]
}
```

Nie jest to błąd pamięci, ale pułapka: blok „gubi" zmienną zadeklarowaną wyżej,
a przypisanie wewnątrz tworzy nową. W praktyce lepiej nie używać samotnych `{ }`
jako grup; w etapie 5.4 taka grupa w `core/sql.core` dała dodatkowo crasującą
binarkę (`{` bez nagłówka po `if` — po zamianie na `if 1 == 1 {` problem zniknął).

---

## 8. `var`/`buf` z różnych modułów trafiają w JEDEN symbol — cicha korupcja danych  ✅ NAPRAWIONE (`bf4ae00`)

**Naprawa:** `parse_var_decl` / `parse_buf_decl` zgłaszają teraz `E2010 duplicate
module-level data name`, gdy nazwa już istnieje w przestrzeni nazw programu
(`var` i `buf` dzielą ją wspólnie). Reproduktor jest **odrzucany przy kompilacji**
zamiast liczyć `0`. Kolizja siedziała też w toolchainie (`_st_digits` w
`tools/strata_dev.core` i `tools/strata_cli.core`) — przemianowana na `_dv_st_digits`.
Regresja: `tools/check_repro.py` + `make check-names`.

**Reproduktor w repo:** `core/repro_collide.core` (+ `core/repro_collide_a.core`, `core/repro_collide_b.core`)

```
$ strata run core/repro_collide.core
1002000
0          <-- powinno być 1002000
```

`repro_collide_a.core` ma `var _col: [4]f64`, `repro_collide_b.core` — `buf _col[64]`.
Po `b_fill()` (zapis 64 bajtów przez `__mem_st8`) tablica z modułu A jest **wyzerowana**:
obie deklaracje wskazują tę samą pamięć. Kompilator nie zgłasza ani błędu, ani ostrzeżenia.

Funkcje są bezpieczne — `fn` jest kwalifikowana nazwą modułu:

```
$ strata run core/repro_collide.core     # ra.twice(10) i rb.twice(10)
20
30
```

czyli problem dotyczy wyłącznie danych na poziomie 0 (`var`, `buf`).

**Jak to wyszło (etap 5.4).** `core/sql.core` trzymał hash grup w `buf _ht[917504]`,
a `core/bt.core` cache stron w `var _ht: [16384]i64` (131 072 B). Zapis do hash-mapy
niszczył cache stron — stąd SIGSEGV w `./build/q` **zależny od rozmiaru niepowiązanych
globali**: `buf _pad[1]`/`[64]` przesuwał układ i wywalał program, `[128+]` „leczył”.
To był objaw maskujący, nie przyczyna; tydzień zszedł na szukanie go w zmianach 5.4.

**Obejście w projekcie:** każdy global ma prefiks modułu —
`sql.core`: `_ght`, `_wob`, `_qsrc`; `bt.core`: `_btf8`; `db.core`: `_dbf8`;
`scan.core`: `_scf8`, `_scpun`. Pilnuje tego `make check-names`
(`tools/check_names.py`, liczy kolizje **per binarka** — domknięcie importów —
bo ta sama nazwa w dwóch programach jest tylko kwestią stylu). Stan: **0 kolizji**.

**Do zgłoszenia w STRATA:** kompilator powinien albo prefiksować dane nazwą modułu,
albo odrzucać duplikat na etapie linkowania („duplicate global `_col`: ra.core, rb.core").

---

## 9. ~~Duża nowa funkcja w module psuje stałe `f64(...)`~~ — WYCOFANE (fałszywy alarm)

**Nie ma tu błędu kompilatora.** Wpis zostaje jako lekcja, bo kosztował kilka godzin
i pokazuje, jak łatwo pomylić własny błąd z błędem narzędzia.

**Co zaobserwowałem.** Po dodaniu nowego formattera `REAL` do `core/sql.core`:

```
wsay("C="); wf6(f64(2500)); wsay("\n")     ->  C=250000.0
wsay("C="); wf6(f64(1999)); wsay("\n")     ->  C=1999.0
```

Wzór wyglądał regularnie (`k × 10^(liczba zer końcowych)`), więc uznałem, że
kompilator źle składa stałe. Wykluczyłem rozmiar stałych, liczbę globali, rozmiar
funkcji, stałą `2^53`… i nie sprawdziłem rzeczy najprostszej: **`wf6` to ten sam
formatter, który właśnie debugowałem**. Wypisywał „250000" nie dlatego, że dostał
`250000`, tylko dlatego, że sam dublował zera w części całkowitej (patrz niżej).

**Co było naprawdę.** W `wf6` gałąź dla `E >= 0` drukowała `E+1` cyfr z okna
(część z nich to były śmieci za obciętą mantysą), a druga pętla dopisywała jeszcze
zera-padding — więc liczba z zerami na końcu mantysy wychodziła `×10^z`:

```strata
// źle:                             // dobrze:
loop i <= E { oc(48 + ld8(kp+i)) }  loop i <= E {
loop i > cnt { oc(48); i = i-1 }        if i < cnt { oc(48 + ld8(kp+i)) } else { oc(48) }
                                    }
```

Poprawka: jedna pętla, a zero wolno dopisać **tylko** za ostatnią cyfrą mantysy.
Po niej 199 996 z 200 000 wierszy `bench.db` wypisuje się identycznie jak w sqlite3,
a pozostałe 4 różnice to odchyłki samego sqlite3 (patrz `tools/check_real.py`).

**Wniosek do zapamiętania:** wartość diagnostyczną trzeba wypisywać **niezależnym**
kanałem (np. `wi(i64(...))` na cyfrach albo porównanie z `.dump` przez `sqlite3`).
Wypis przez funkcję, którą się właśnie sprawdza, daje dokładnie ten sam objaw
co błąd, którego szukamy.

## 10. `DELETE` na >65 536 wierszy gubił dane — osierocone poddrzewa w `unlink_empty` ✅ NAPRAWIONE (5.5b)

**Objaw:** `DELETE FROM t WHERE id > 100000` na 200 000 wierszy kończył się
`ERR DELETE: bt.delete_row = -1` i wycofaniem całej instrukcji; `DELETE FROM t
WHERE id > 0` zostawiał szczątki i psuł indeks (`wrong # of entries`).

**Przyczyna:** `unlink_empty()` (etap 5.3) odlinkowywał pusty liść, ale gdy
rodzic tracił ostatnią komórkę, jego jedyne dziecko zostawało osierocone —
drzewo wskazywało zwolnioną stronę, a poddrzewo znikało z zasięgu. Korzeń
mógł dodatkowo trafić do freelisty (jego numer trzyma schemat w stronie 1),
a separatory węzłów drzewa tabeli nie były naprawiane w górę po utracie
skrajnie prawej komórki.

**Naprawa:** podmiana wskaźnika na ocalałe dziecko zamiast osierocenia,
zwijanie korzenia (treść dziecka → strona korzenia), korzeń nigdy nie jest
zwalniany, naprawa separatorów w górę; przy podmianie komórka z kluczem
zostaje, więc nie wolno jej klucza wstawiać ponownie (inaczej duplikat wpisu).

**Regresja:** `make check-mass` (2 i 3 porcje, kasowanie wszystkiego,
`UPDATE 191k + DELETE 20k`) — porównanie z sqlite3, `integrity_check`
i licznik wpisów w indeksie.
