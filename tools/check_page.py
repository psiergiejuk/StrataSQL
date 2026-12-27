#!/usr/bin/env python3
"""check_page.py — odbiór etapu 5.0 (enkoder strony).

Sprawdza sześć rzeczy na kopii build/bench.db przepisanej przez build/pgtest:

  1. PRAGMA integrity_check w sqlite3 = "ok"
  2. .dump ma ten sam sha256 co oryginał (cała treść, nie tylko tabele)
  3. plik naprawdę różni się bajtami od oryginału (to nie jest kopia 1:1)
  4. idempotencja: pgtest(canon) == canon, bajt w bajt (forma jest punktem stałym)
  5. czytnik projektu (build/q) daje identyczne wyjście na obu plikach
  6. sqlite3 potrafi do przepisanego pliku zapisać (INSERT/UPDATE/DELETE)
     i po zapisie integrity_check nadal jest "ok"

Kod wyjścia 0 = wszystko przeszło.
"""
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "build", "bench.db")
PGTEST = os.path.join(ROOT, "build", "pgtest")
Q = os.path.join(ROOT, "build", "q")

fails = []


def ok(label, cond, detail=""):
    print(f"{'OK  ' if cond else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")
    if not cond:
        fails.append(label)


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dump_sha(path):
    out = subprocess.run(["sqlite3", path, ".dump"], capture_output=True, check=True).stdout
    return hashlib.sha256(out).hexdigest()


def integrity(path):
    con = sqlite3.connect(path)
    try:
        rows = con.execute("PRAGMA integrity_check").fetchall()
    finally:
        con.close()
    return [r[0] for r in rows]


def main():
    if not os.path.exists(PGTEST):
        subprocess.run(["make", "-C", ROOT, "build/pgtest"], check=True)
    tmp = tempfile.mkdtemp(prefix="pgcheck-")
    canon = os.path.join(tmp, "canon.db")
    canon2 = os.path.join(tmp, "canon2.db")
    rw = os.path.join(tmp, "rw.db")
    try:
        npage = os.path.getsize(SRC) // 4096
        print(f"źródło: {SRC} ({os.path.getsize(SRC)} B, {npage} stron)\n")

        run = subprocess.run([PGTEST, SRC, canon], capture_output=True, text=True)
        ok("pgtest zakończył się kodem 0", run.returncode == 0, f"kod {run.returncode}")
        print()

        ic = integrity(canon)
        ok("integrity_check = ok", ic == ["ok"], "; ".join(ic[:3]))

        ok("dump ma ten sam sha256", dump_sha(SRC) == dump_sha(canon), dump_sha(canon)[:16])

        diff = sum(1 for a, b in zip(open(SRC, "rb").read(), open(canon, "rb").read()) if a != b)
        ok("plik naprawdę przepisany", diff > 0, f"{diff} różnych bajtów z {os.path.getsize(SRC)}")

        subprocess.run([PGTEST, canon, canon2], capture_output=True, check=True)
        ok("idempotencja (canon -> canon jest punktem stałym)", sha(canon) == sha(canon2))

        if os.path.exists(Q):
            a = subprocess.run([Q, SRC], capture_output=True, text=True).stdout
            b = subprocess.run([Q, canon], capture_output=True, text=True).stdout
            ok("czytnik projektu: identyczne wyjście", a == b, f"{len(a.splitlines())} linii")
        else:
            print("(pomijam czytnik: brak build/q)")

        shutil.copy(canon, rw)
        con = sqlite3.connect(rw)
        con.executescript(
            "INSERT INTO t(id,cat,val,n) VALUES (200001,'catX',1.5,7);"
            "UPDATE t SET val = val + 1 WHERE id <= 100;"
            "DELETE FROM t WHERE id % 1000 = 0;"
        )
        con.commit()
        n = con.execute("SELECT count(*) FROM t").fetchone()[0]
        con.close()
        ic2 = integrity(rw)
        ok("sqlite3 zapisuje do przepisanego pliku", ic2 == ["ok"], f"po DML: {n} wierszy")
        ok("liczba wierszy po DML zgodna", n == 200000 + 1 - 200, str(n))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print(f"BLAD: {len(fails)} niepowodzeń: {', '.join(fails)}")
        return 1
    print("OK: etap 5.0 — wszystkie 7 kontroli przeszło")
    return 0


if __name__ == "__main__":
    sys.exit(main())
