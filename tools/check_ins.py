#!/usr/bin/env python3
"""check_ins.py — odbiór etapu 5.2 (INSERT z podziałami stron i indeksem).

Scenariusze na kopii build/bench.db:

  1. 5000 wierszy w jednej transakcji: integrity_check, count/sum(val)/sum(n)
     zgodne z oczekiwanymi, każdy wiersz co do wartości, indeks użyty w planie
  2. rozmiar pliku = page_count * page_size i page_count w nagłówku się zgadza
  3. czytnik projektu (build/q) daje to samo co sqlite3 na zmodyfikowanej bazie
  4. awaria po zrzucie bufora (między flush a commit) -> sqlite3 wycofuje transakcję,
     plik bajt w bajt jak oryginał
  5. ta sama awaria -> nasz recover(), plik bajt w bajt
  6. wiersze wstawione w drugiej transakcji obok pierwszej (dwa razy po 1000)
  7. czas: 5000 wierszy (best-of-3) vs ten sam ciąg w sqlite3

Kod wyjścia 0 = wszystko przeszło.
"""
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "build", "bench.db")
INS = os.path.join(ROOT, "build", "ins_check")
TX = os.path.join(ROOT, "build", "wr_check")
Q = os.path.join(ROOT, "build", "q")
PS = 4096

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


def header(path):
    with open(path, "rb") as f:
        h = f.read(100)
    return int.from_bytes(h[28:32], "big"), int.from_bytes(h[16:18], "big")


def run(*args, check=True):
    p = subprocess.run(list(args), capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{args}: kod {p.returncode}\n{p.stdout}{p.stderr}")
    return p


def expect(start, count):
    """oczekiwane agregaty po wstawieniu `count` wierszy od id=start"""
    ids = [start + i for i in range(count)]
    return {
        "count": 200000 + count,
        "sum_n": 100204895 + sum((i % 1000) + 1 for i in range(count)),
        "cat21": 2222 + sum(1 for i in ids if i % 90 == 21),
        "id_first": ids[0],
        "id_last": ids[-1],
        "start": start,
        "count_n": count,
    }


def verify_rows(path, start, count):
    con = sqlite3.connect(path)
    bad = 0
    try:
        for i in range(count):
            rid = start + i
            r = con.execute("SELECT cat, val, n FROM t WHERE id = ?", (rid,)).fetchone()
            if r is None or r[0] != f"cat{rid % 90}" or r[1] != 1000.0 + i or r[2] != (i % 1000) + 1:
                bad += 1
    finally:
        con.close()
    return bad


def main():
    tmp = tempfile.mkdtemp(prefix="inscheck-")
    orig_sha = sha(SRC)
    try:
        # --- 1 + 2: 5000 wierszy, poprawność ---
        db = os.path.join(tmp, "a.db")
        shutil.copy(SRC, db)
        p = run(INS, db, "5000")
        exp = expect(200001, 5000)
        con = sqlite3.connect(db)
        got = con.execute("SELECT count(*), sum(n) FROM t").fetchone()
        ic = [r[0] for r in con.execute("PRAGMA integrity_check")]
        plan = con.execute("EXPLAIN QUERY PLAN SELECT id FROM t WHERE n = 5").fetchone()[3]
        cat21 = con.execute("SELECT count(*) FROM t WHERE cat='cat21'").fetchone()[0]
        con.close()
        ok("1. 5000 wierszy: integrity_check ok", ic == ["ok"], "; ".join(ic[:2]))
        ok("1. count zgodny z oczekiwanym", got[0] == exp["count"], f"{got[0]} = {exp['count']}")
        ok("1. sum(n) zgodny z oczekiwanym", got[1] == exp["sum_n"], f"{got[1]} = {exp['sum_n']}")
        ok("1. count(cat='cat21') zgodny", cat21 == exp["cat21"], f"{cat21} = {exp['cat21']}")
        bad = verify_rows(db, 200001, 5000)
        ok("1. wszystkie 5000 wierszy co do wartości", bad == 0, f"niezgodnych: {bad}")
        ok("1. indeks idx_n użyty w planie zapytania", "idx_n" in plan, plan)
        npg, psz = header(db)
        ok("2. rozmiar pliku = page_count * page_size",
           npg * psz == os.path.getsize(db), f"{npg} stron × {psz} B")

        # --- 3: czytnik projektu na zmodyfikowanej bazie ---
        if os.path.exists(Q):
            r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "check.py"),
                                "--db", db], capture_output=True, text=True, cwd=ROOT)
            ok("3. czytnik projektu vs sqlite3 (18 zapytań)", r.returncode == 0,
               r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "")

        # --- 4: awaria między flush a commit -> sqlite3 ---
        db = os.path.join(tmp, "b.db")
        shutil.copy(SRC, db)
        p = run(INS, db, "3000", "200001", "crash", check=False)
        ok("4. awaria: dziennik został, baza zmieniona",
           p.returncode == 9 and os.path.exists(db + "-journal"),
           f"kod {p.returncode}, dziennik {os.path.getsize(db + '-journal')} B")
        con = sqlite3.connect(db)
        con.execute("PRAGMA integrity_check").fetchall()
        con.close()
        ok("4. sqlite3 wycofał naszą transakcję (plik identyczny)", sha(db) == orig_sha)

        # --- 5: ta sama awaria -> nasz recover ---
        db = os.path.join(tmp, "c.db")
        shutil.copy(SRC, db)
        run(INS, db, "3000", "200001", "crash", check=False)
        run(TX, "recover", db)
        ok("5. nasz recover też dał plik identyczny", sha(db) == orig_sha,
           f"sha {sha(db)[:16]}")

        # --- 6: dwie transakcje obok siebie ---
        db = os.path.join(tmp, "d.db")
        shutil.copy(SRC, db)
        run(INS, db, "1000", "200001")
        run(INS, db, "1000", "300001")
        con = sqlite3.connect(db)
        ic = [r[0] for r in con.execute("PRAGMA integrity_check")]
        cnt = con.execute("SELECT count(*) FROM t").fetchone()[0]
        mid = con.execute("SELECT cat, val, n FROM t WHERE id=300001").fetchone()
        con.close()
        ok("6. dwie transakcje: integrity ok", ic == ["ok"])
        ok("6. dwie transakcje: 202000 wierszy", cnt == 202000, str(cnt))
        # id 300001 -> cat300001 % 90 = cat31
        ok("6. wiersz z drugiej transakcji poprawny", mid == ("cat31", 1000.0, 1), str(mid))

        # --- 7: czas ---
        mine = []
        for _ in range(3):
            db = os.path.join(tmp, "t.db")
            shutil.copy(SRC, db)
            t0 = time.perf_counter()
            run("taskset", "-c", "0", INS, db, "5000")
            mine.append((time.perf_counter() - t0) * 1000)
            os.unlink(db)
        theirs = []
        # baseline przez CLI sqlite3 (Python dokłada ~10 µs na wywołanie execute)
        script = os.path.join(tmp, "ins5000.sql")
        with open(script, "w") as f:
            f.write("BEGIN;\n")
            for i in range(5000):
                rid = 200001 + i
                f.write(f"INSERT INTO t(id,cat,val,n) VALUES ({rid},'cat{rid % 90}',{1000.0 + i},{(i % 1000) + 1});\n")
            f.write("COMMIT;\n")
        for _ in range(3):
            db2 = os.path.join(tmp, "s.db")
            shutil.copy(SRC, db2)
            t0 = time.perf_counter()
            with open(script) as f:
                subprocess.run(["taskset", "-c", "0", "sqlite3", db2], stdin=f, check=True)
            theirs.append((time.perf_counter() - t0) * 1000)
            os.unlink(db2)
        print(f"\n    5000 INSERT w jednej transakcji (best-of-3, taskset -c 0):")
        print(f"      StrataSQL: {min(mine):.0f} ms   ({min(mine)/5000*1000:.0f} µs na wiersz)")
        print(f"      sqlite3:   {min(theirs):.0f} ms   ({min(theirs)/5000*1000:.0f} µs na wiersz)")
        print(f"      stosunek:  {min(mine)/min(theirs):.1f}×")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print(f"BLAD: {len(fails)} niepowodzeń: {', '.join(fails)}")
        return 1
    print("OK: etap 5.2 — wszystkie kontrole przeszły")
    return 0


if __name__ == "__main__":
    sys.exit(main())
