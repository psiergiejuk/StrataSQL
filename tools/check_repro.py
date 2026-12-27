#!/usr/bin/env python3
"""check_repro.py — reproduktory błędów kompilatora jako testy regresji.

Każdy wpis mówi, czego dziś oczekujemy (po naprawach w `docs/BUGS-STRATA.md`):

  BUG #2  pętla z wywołaniem w warunku nie może zgubić licznika
  BUG #8  duplikat nazwy `var`/`buf` w dwóch modulach = błąd E2010
  BUG #6  nadmiarowy `}` nadal przechodzi (otwarte — oczekujemy braku błędu)

    python3 tools/check_repro.py
"""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRATA = os.environ.get("STRATA", os.path.join(ROOT, "..", "Strata", "build", "strata"))


def run(args, cwd=None):
    p = subprocess.run([STRATA] + args, cwd=cwd or ROOT, capture_output=True,
                       text=True, errors="replace", timeout=300)
    return p.returncode, p.stdout + p.stderr


def main():
    fails = []
    if not os.path.exists(STRATA):
        print(f"brak kompilatora {STRATA}", file=sys.stderr)
        return 2

    # --- BUG #2: licznik lokalny w pętli z wywołaniem w warunku -------------
    rc, out = run(["run", "core/repro_loop_reg.core"])
    ok = rc == 0 and out.split() == ["10", "30", "100"]
    print(f"{'OK  ' if ok else 'FAIL'}  BUG #2: pętla z wywołaniem w warunku "
          f"(oczek. 10/30/100) — rc={rc} {out.strip()[:80]}")
    if not ok:
        fails.append("BUG #2")

    # --- BUG #8: duplikat nazwy danych w dwóch modułach ---------------------
    rc, out = run(["check", "core/repro_collide.core"])
    ok = rc != 0 and "E2010" in out and "_col" in out
    print(f"{'OK  ' if ok else 'FAIL'}  BUG #8: duplikat `buf _col`/`var _col` "
          f"odrzucony z E2010 — rc={rc}")
    if not ok:
        fails.append("BUG #8")

    # --- BUG #6 (otwarte): nadmiarowy `}` wciąż przechodzi -----------------
    rc, out = run(["build", "core/repro_braces.core", "-o", "/tmp/repro_braces.bin"])
    ok = rc == 0
    print(f"{'ZNANE' if ok else 'ZMIANA'}  BUG #6: nadmiarowy `}}` nadal przyjmowany "
          f"(rc={rc}) — jeśli to ZMIANA, kompilator go naprawił i wpis można usunąć")
    return 0 if not fails else 1


if __name__ == "__main__":
    sys.exit(main())
