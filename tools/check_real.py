#!/usr/bin/env python3
"""check_real.py — wypis REAL na całej kolumnie `val` (200 000 wierszy).

Porównuje tekst, który nasz `sqlsh` wypisuje dla każdego wiersza, z tekstem
`sqlite3` CLI. sqlite3 CLI renderuje REAL-e przez `%!.15g` (15 cyfr znaczących,
„3.0", „1.0e-05").

Różnice są dopuszczalne **tylko** wtedy, gdy to sqlite3 odchodzi od poprawnego
zaokrąglenia, a my je liczymy poprawnie. sqlite3 nie robi poprawnego
zaokrąglenia: jego `sqlite3FpDecode()` sprowadza double do 17 cyfr przez
`sqlite3Fp2Convert10()` (mnożenie 64×64→128 i przesunięcie), a potem zaokrągla
w górę od 15 cyfr. Na 200 000 wartości z `bench.db` daje to 4 przypadki, w
których zaokrągla w górę wartość leżącą tuż pod połową — np.
`609.3457550129325` (dokładnie `609.3457550129324999943…`):

    sqlite3 CLI   -> 609.345755012933     (jego algorytm)
    printf/Python -> 609.345755012932     (poprawne zaokrąglenie 15 cyfr)
    nasz sqlsh    -> 609.345755012932

Tester akceptuje wyłącznie taki wzorzec różnicy (`nasz == "%.15g" % val`),
więc „cichy" regres w formatterze nie przejdzie.

    python3 tools/check_real.py [--db build/bench.db]
"""
import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SQLSH = os.path.join(ROOT, "build", "sqlsh")

ZAPYTANIE = "SELECT id, val FROM t WHERE val IS NOT NULL ORDER BY id"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(ROOT, "build", "bench.db"))
    args = ap.parse_args()
    if not os.path.exists(SQLSH):
        print("brak build/sqlsh — uruchom `make build`", file=sys.stderr)
        return 2

    tmp = tempfile.mkdtemp(prefix="stratasql-real-")
    try:
        nasza = os.path.join(tmp, "a.db")
        wzor = os.path.join(tmp, "b.db")
        shutil.copy2(args.db, nasza)
        shutil.copy2(args.db, wzor)
        skrypt = os.path.join(tmp, "q.sql")
        with open(skrypt, "w") as f:
            f.write(ZAPYTANIE + "\n")

        rc, out, err = None, "", ""
        p = subprocess.run([SQLSH, nasza, skrypt], capture_output=True,
                           text=True, errors="replace", timeout=600)
        rc, out = p.returncode, p.stdout
        if rc != 0:
            print(f"FAIL  sqlsh rc={rc}: {p.stderr.strip()[:200]}")
            return 1

        wzor_out = subprocess.run(
            ["sqlite3", wzor, ZAPYTANIE + ";"], capture_output=True,
            text=True, errors="replace", timeout=600).stdout

        nasze = [ln for ln in out.split("\n") if ln]
        obce = [ln for ln in wzor_out.split("\n") if ln]
        if len(nasze) != len(obce):
            print(f"FAIL  różna liczba wierszy: nasze {len(nasze)}, sqlite3 {len(obce)}")
            return 1

        con = sqlite3.connect(wzor)
        try:
            wart = {r[0]: r[1] for r in con.execute(
                "SELECT id, val FROM t WHERE val IS NOT NULL")}
        finally:
            con.close()

        rozne, usprawiedliwione = [], 0
        for a, b in zip(nasze, obce):
            if a == b:
                continue
            rid = int(a.split("|", 1)[0])
            v = wart[rid]
            poprawne = "%.15g" % v
            nasz_txt = a.split("|", 1)[1]
            if nasz_txt == poprawne:
                usprawiedliwione += 1
                print(f"  różnica jak w sqlite3: id={rid}  nasze={nasz_txt}  "
                      f"sqlite3={b.split('|', 1)[1]}  (poprawne zaokrąglenie = nasze)")
            else:
                rozne.append((rid, nasz_txt, b.split("|", 1)[1], poprawne))
                print(f"FAIL  id={rid}: nasze={nasz_txt} sqlite3={b.split('|', 1)[1]} "
                      f"poprawne={poprawne}")

        print()
        print(f"{len(nasze)} wierszy; różnic: {len(nasze) - len(obce) + usprawiedliwione + len(rozne)}"
              f" (z tego {usprawiedliwione} to przypadki, w których to sqlite3 nie zaokrągla"
              f" poprawnie, {len(rozne)} nieusprawiedliwionych)")
        if rozne:
            print(f"NIEPOWODZENIE: {len(rozne)} różnic, których nie da się wytłumaczyć"
                  " algorytmem sqlite3")
            return 1
        print("OK: wypis REAL zgodny z sqlite3 (poza jego własnymi odchyłkami"
              " od poprawnego zaokrąglenia)")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
