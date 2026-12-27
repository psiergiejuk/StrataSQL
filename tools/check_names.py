#!/usr/bin/env python3
"""check_names.py — kolizje nazw danych między modułami `core/*.core`.

Kompilator STRATA (BUG #8 w docs/BUGS-STRATA.md) **nie rozdziela przestrzeni
nazw danych** (`var` / `buf`) między modułami: dwie deklaracje tejże nazwy
w dwóch plikach trafiają do JEDNEGO symbolu. Funkcje (`fn`) są bezpieczne —
są kwalifikowane nazwą modułu (`ra.twice` i `rb.twice` to dwie różne funkcje).

Minimalny reproduktor (sprawdzony, `core/repro_collide`):

    // ra.core                    // rb.core            // rc.core
    var _col: [4]f64              buf _col[64]          import ra
    fn a_set() { ... }            fn b_fill() { ... }   import rb
                                                         ra.a_set(); print(ra.a_get())  // 1002000
                                                         rb.b_fill(); print(ra.a_get()) // 0 (!)

Zapis do bufora z `rb.core` wyzerował tablicę z `ra.core`, bez ostrzeżenia
kompilatora. Tak właśnie `buf _ht[917504]` z `sql.core` (hash grup) dzielił
pamięć z `var _ht[16384]i64` z `bt.core` (cache stron) i wywalał `./build/q`
SIGSEGV-em zależnym od rozmiaru *innych* globali.

Narzędzie liczy kolizje **per binarka** (domknięcie importów): nazwa używana
w dwóch modułach, które nigdy nie trafiają do jednego programu, jest tylko
zmartwieniem stylu, a nie błędem.

    python3 tools/check_names.py          # 0 = brak kolizji w żadnej binarce
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CORE = os.path.join(ROOT, "core")

decl = re.compile(r"^(var|buf|fn|pub\s+fn)\s+([A-Za-z_][A-Za-z0-9_]*)")
imp = re.compile(r"^import\s+([A-Za-z_][A-Za-z0-9_]*)")


def scan(path):
    """Zwraca (dane, funkcje, importy) z jednego pliku."""
    data, fns, imports = [], [], []
    with open(path, encoding="utf-8", errors="replace") as f:
        for ln in f:
            if ln.startswith(("//", " ", "\t", "}", "#")):
                continue
            m = imp.match(ln)
            if m:
                imports.append(m.group(1))
                continue
            m = decl.match(ln)
            if m:
                kind = m.group(1).split()[-1]
                if kind == "fn":
                    fns.append(m.group(2))
                else:
                    data.append((m.group(2), kind))
    return data, fns, imports


def main():
    # reproduktory (repro_*.core) celowo łamią zasadę — pomijamy je
    files = sorted(os.path.join(CORE, f) for f in os.listdir(CORE)
                   if f.endswith(".core") and not f.startswith("repro_"))
    data, fns, imports = {}, {}, {}
    dup_in_file = []
    for path in files:
        mod = os.path.basename(path)[:-5]
        d, f, i = scan(path)
        seen = {}
        for name, kind in d + [(x, "fn") for x in f]:
            if name in seen:
                dup_in_file.append((mod, name, seen[name], kind))
            seen[name] = kind
        data[mod] = d
        fns[mod] = f
        imports[mod] = [x for x in i if not x.startswith("std")]

    def closure(mod, acc=None):
        if acc is None:
            acc = set()
        if mod in acc:
            return acc
        acc.add(mod)
        for nxt in imports.get(mod, []):
            if nxt in data:
                closure(nxt, acc)
        return acc

    # kolizje per binarka
    reported = {}
    for root in sorted(data):
        clo = closure(root)
        by_name = {}
        for mod in clo:
            for name, kind in data[mod]:
                by_name.setdefault(name, []).append((mod, kind))
        for name, occ in by_name.items():
            mods = frozenset(m for m, _ in occ)
            if len(mods) > 1:
                key = (name, mods)
                reported.setdefault(key, []).append(root)

    bad = 0
    for (name, mods), roots in sorted(reported.items(), key=lambda kv: kv[0][0]):
        occ = sorted((m, k) for m in mods for k, kk in [("", "")] for m2, k in [] ) if False else None
        pairs = []
        for mod in sorted(mods):
            for n, k in data[mod]:
                if n == name:
                    pairs.append(f"{mod}.core({k})")
        print(f"KOLIZJA W BINARCE  {name}: " + ", ".join(pairs)
              + f"   [używane przez: {', '.join(sorted(roots))}]")
        bad += 1

    for mod, name, k1, k2 in dup_in_file:
        print(f"DUPLIKAT W PLIKU   {mod}.core: {name} ({k1} -> {k2})")
        bad += 1

    # informacyjnie: ta sama nazwa w różnych binarkach
    per_name = {}
    for mod, items in data.items():
        for name, kind in items:
            per_name.setdefault(name, set()).add(mod)
    info = {n: m for n, m in per_name.items() if len(m) > 1
            and not any(n == nm and m & mods for (nm, mods) in reported)}

    n_names = sum(len(v) for v in data.values())
    print()
    if info:
        print(f"informacyjnie: {len(info)} nazw danych powtarza się w różnych binarkach "
              f"(nieszkodliwe, ale utrudnia czytanie): " + ", ".join(sorted(info)))
    if bad == 0:
        print(f"OK: brak kolizji nazw danych w żadnej binarce  "
              f"({len(files)} plików, {n_names} deklaracji var/buf, "
              f"{sum(len(v) for v in fns.values())} funkcji)")
        return 0
    print(f"{bad} kolizji  ({len(files)} plików, {n_names} deklaracji var/buf)")
    return 1


if __name__ == "__main__":
    sys.exit(main())
