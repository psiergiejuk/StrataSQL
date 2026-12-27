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

## 2. Lokalna zmienna w pętli `loop <wywołanie z innego modułu> == 1` jest niszczona ⚠️ OTWARTE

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
