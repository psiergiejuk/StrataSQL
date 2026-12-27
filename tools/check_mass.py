#!/usr/bin/env python3
"""check_mass.py — masowe DELETE/UPDATE (etap 5.5b).

Pilnuje przypadków, które psują się dopiero przy dużej liczbie wierszy:

  1. DELETE > BATCH (65 536) wierszy: stan końcowy i integrity_check zgodne
     z sqlite3. Takie usunięcie idzie w kilku porcjach, a między porcjami
     jest flush + ponowne otwarcie pliku — to była droga do utraty danych
     („bt.delete_row = -1" przy 65 tys. wierszy, patrz docs/BUGS-STRATA.md #10).
  2. DELETE wszystkich wierszy: tabela i indeks puste, integrity ok,
     zero wpisów w indeksie (korzeń zostaje jako pusty liść).
  3. UPDATE 191 tys. + DELETE 20 tys.: stan identyczny z sqlite3, integrity ok.
  4. po każdym kroku: licznik wpisów w indeksie == liczba wierszy w tabeli.
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "build", "bench.db")
SH = os.path.join(ROOT, "build", "sqlsh")

fails = []


def ok(label, cond, detail=""):
    print(f"{'OK  ' if cond else 'FAIL'}  {label}{(' — ' + detail) if detail else ''}")
    if not cond:
        fails.append(label)


def q(db, sql):
    con = sqlite3.connect(db)
    try:
        return con.execute(sql).fetchall()
    finally:
        con.close()


def integrity(db):
    return q(db, "pragma integrity_check")[0][0]


def run(sql):
    """Wykonuje SQL naszym silnikiem na świeżej kopii bench.db, zwraca ścieżkę."""
    tmp = tempfile.mkdtemp(prefix="mass_")
    db = os.path.join(tmp, "b.db")
    shutil.copy2(SRC, db)
    script = os.path.join(tmp, "s.sql")
    with open(script, "w") as f:
        f.write(sql if sql.endswith("\n") else sql + "\n")
    r = subprocess.run([SH, db, script], capture_output=True, text=True, errors="replace")
    return db, r


def state(db):
    return q(db, "select count(*), coalesce(sum(n), 0) from t")[0]


def ref_state(sql):
    tmp = tempfile.mkdtemp(prefix="massref_")
    db = os.path.join(tmp, "b.db")
    shutil.copy2(SRC, db)
    con = sqlite3.connect(db)
    try:
        for stmt in sql.split("\n"):
            stmt = stmt.strip()
            if stmt:
                con.execute(stmt)
        con.commit()
    finally:
        con.close()
    return db


def case(label, sql):
    db, r = run(sql)
    rdb = ref_state(sql)
    ours, ref = state(db), state(rdb)
    i1, i2 = integrity(db), integrity(rdb)
    icnt = q(db, "select count(*) from t indexed by idx_n where n is null or n >= 0")[0][0]
    ok(f"{label}: count/sum", ours == ref, f"{ours} vs sqlite3 {ref}")
    ok(f"{label}: integrity", i1 == "ok" and i2 == "ok", f"nasze={i1} sqlite3={i2}")
    ok(f"{label}: wpisów w indeksie == wierszy", icnt == ours[0], f"{icnt} vs {ours[0]}")
    ok(f"{label}: brak błędów wykonania", r.returncode == 0 and "ERR" not in r.stdout,
       (r.stdout.strip().splitlines() or ["-"])[-1][:60])


def main():
    if not os.path.exists(SH):
        print(f"brak {SH} — najpierw `make build`")
        return 2
    print("== masowe operacje na build/bench.db (200 000 wierszy)")
    case("DELETE 100 tys. (2 porcje)", "DELETE FROM t WHERE id > 100000")
    case("DELETE 165 tys. (3 porcje)", "DELETE FROM t WHERE id < 165537")
    case("DELETE wszystkiego", "DELETE FROM t WHERE id > 0")
    case("UPDATE 191 tys. + DELETE 20 tys.",
         "UPDATE t SET n = n + 1 WHERE id > 5000\nDELETE FROM t WHERE id > 180000")
    print()
    if fails:
        print(f"FAIL: {len(fails)} — {fails}")
        return 1
    print("WSZYSTKO OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
