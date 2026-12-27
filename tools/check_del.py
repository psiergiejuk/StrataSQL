#!/usr/bin/env python3
"""check_del.py — odbiór etapu 5.3 (DELETE, UPDATE, freelist).

  1. INSERT 5000 + DELETE 5000 -> baza wraca do stanu wyjściowego: count i sumy
     identyczne z oryginałem, integrity_check ok, freelist > 0
  2. zwolnione strony wracają do obiegu: drugi INSERT nie zwiększa page_count
  3. UPDATE 1000 wierszy (val + indeksowana kolumna n): wartości zgodne,
     starych wpisów w indeksie nie ma, integrity_check ok
  4. czytnik projektu (build/q) zgadza się z sqlite3 na bazie po DML
  5. DELETE nieistniejącego wiersza -> błąd, baza bez zmian
  6. awaria między flush a commit przy DELETE -> sqlite3 i nasz recover
     przywracają stan sprzed transakcji (bajt w bajt)
  7. czas: DELETE 5000 i UPDATE 1000 vs te same operacje w sqlite3 CLI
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
DML = os.path.join(ROOT, "build", "dml_check")
TX = os.path.join(ROOT, "build", "wr_check")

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


def run(*args, check=True):
    p = subprocess.run(list(args), capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"{args}: kod {p.returncode}\n{p.stdout}{p.stderr}")
    return p


def agg(path):
    con = sqlite3.connect(path)
    try:
        cnt, sv, sn = con.execute("SELECT count(*), sum(val), sum(n) FROM t").fetchone()
        ic = [r[0] for r in con.execute("PRAGMA integrity_check")]
        pages = con.execute("PRAGMA page_count").fetchone()[0]
        free = con.execute("PRAGMA freelist_count").fetchone()[0]
    finally:
        con.close()
    return cnt, sv, sn, ic, pages, free


def cli(db, sql):
    subprocess.run(["taskset", "-c", "0", "sqlite3", db], input=sql, text=True, check=True)


def main():
    tmp = tempfile.mkdtemp(prefix="delcheck-")
    base = agg(SRC)
    print(f"źródło: count={base[0]}, sum(val)={base[1]:.4f}, sum(n)={base[2]}, stron={base[4]}\n")
    try:
        # --- 1 + 2 ---
        db = os.path.join(tmp, "a.db")
        shutil.copy(SRC, db)
        run(INS, db, "5000")
        after_ins = agg(db)
        run(DML, db, "del", "200001", "5000")
        cnt, sv, sn, ic, pages, free = agg(db)
        ok("1. po DELETE 5000: integrity_check ok", ic == ["ok"], "; ".join(ic[:2]))
        ok("1. po DELETE: count wrócił do 200000", cnt == base[0], f"{cnt} = {base[0]}")
        ok("1. po DELETE: sum(val) identyczna z oryginałem", abs(sv - base[1]) < 1e-6,
           f"{sv:.4f} vs {base[1]:.4f}")
        ok("1. po DELETE: sum(n) identyczna", sn == base[2], f"{sn} = {base[2]}")
        ok("1. po DELETE: są strony na freeliscie", free > 0, f"{free} stron wolnych")
        run(INS, db, "1000", "300001")
        _, _, _, ic2, pages2, free2 = agg(db)
        ok("2. zwolnione strony wróciły do obiegu", pages2 == pages,
           f"stron {pages} -> {pages2}, wolnych {free} -> {free2}")
        ok("2. integrity_check po ponownym INSERT", ic2 == ["ok"])

        # --- 3 ---
        db = os.path.join(tmp, "b.db")
        shutil.copy(SRC, db)
        run(INS, db, "1000", "200001")
        run(DML, db, "upd", "200001", "1000", "500")
        con = sqlite3.connect(db)
        rows = con.execute("SELECT id, val, n FROM t WHERE id IN (200001,200500,201000) ORDER BY id").fetchall()
        stale = con.execute("SELECT count(*) FROM t WHERE n<=500 AND id>200000").fetchone()[0]
        byidx = con.execute("SELECT count(*) FROM t WHERE n=501").fetchone()[0]
        ic = [r[0] for r in con.execute("PRAGMA integrity_check")]
        con.close()
        exp = [(200001, 5000.0, 501), (200500, 5499.0, 1000), (201000, 5999.0, 1500)]
        ok("3. UPDATE: wartości zgodne z oczekiwanymi", rows == exp, str(rows))
        ok("3. UPDATE: brak starych wpisów w indeksie", stale == 0, f"{stale}")
        ok("3. UPDATE: integrity_check ok", ic == ["ok"])
        ok("3. UPDATE: indeks widzi nowe wartości", byidx > 0, f"n=501 -> {byidx} wierszy")

        # --- 4 ---
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "check.py"), "--db", db],
                           capture_output=True, text=True, cwd=ROOT)
        ok("4. czytnik projektu vs sqlite3 po DML", r.returncode == 0,
           r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "")

        # --- 5 ---
        db = os.path.join(tmp, "c.db")
        shutil.copy(SRC, db)
        before = sha(db)
        p = run(DML, db, "del", "999999", "1", check=False)
        ok("5. DELETE nieistniejącego wiersza kończy się błędem", p.returncode != 0,
           f"kod {p.returncode}")
        ok("5. baza bez zmian po nieudanym DELETE", sha(db) == before)

        # --- 6 ---
        db = os.path.join(tmp, "d.db")
        shutil.copy(SRC, db)
        run(INS, db, "1000", "200001")
        snapshot = os.path.join(tmp, "snap.db")
        shutil.copy(db, snapshot)
        p = run(DML, db, "delcrash", "200001", "1000", check=False)
        ok("6. awaria przy DELETE: dziennik został, baza zmieniona",
           p.returncode == 9 and os.path.exists(db + "-journal"),
           f"kod {p.returncode}, dziennik {os.path.getsize(db + '-journal')} B")
        con = sqlite3.connect(db)
        con.execute("PRAGMA integrity_check").fetchall()
        con.close()
        ok("6. sqlite3 wycofał nasze DELETE (stan sprzed transakcji)",
           sha(db) == sha(snapshot), f"sha {sha(db)[:16]} vs {sha(snapshot)[:16]}")
        db2 = os.path.join(tmp, "e.db")
        shutil.copy(snapshot, db2)
        run(DML, db2, "delcrash", "200001", "1000", check=False)
        run(TX, "recover", db2)
        ok("6. nasz recover też przywrócił stan sprzed transakcji",
           sha(db2) == sha(snapshot))

        # --- 7: czas vs sqlite3 CLI ---
        mine_del, theirs_del = [], []
        for _ in range(3):
            d = os.path.join(tmp, "t1.db")
            shutil.copy(SRC, d)
            run(INS, d, "5000")
            t0 = time.perf_counter()
            run("taskset", "-c", "0", DML, d, "del", "200001", "5000")
            mine_del.append((time.perf_counter() - t0) * 1000)
            os.unlink(d)
        for _ in range(3):
            d = os.path.join(tmp, "t2.db")
            shutil.copy(SRC, d)
            cli(d, "BEGIN;\n" + "".join(
                f"INSERT INTO t(id,cat,val,n) VALUES ({200001+i},'cat{(200001+i)%90}',{1000.0+i},{(i%1000)+1});\n"
                for i in range(5000)) + "COMMIT;\n")
            t0 = time.perf_counter()
            cli(d, "BEGIN;\nDELETE FROM t WHERE id BETWEEN 200001 AND 205000;\nCOMMIT;\n")
            theirs_del.append((time.perf_counter() - t0) * 1000)
            os.unlink(d)
        mine_upd, theirs_upd = [], []
        for _ in range(3):
            d = os.path.join(tmp, "t3.db")
            shutil.copy(SRC, d)
            run(INS, d, "1000")
            t0 = time.perf_counter()
            run("taskset", "-c", "0", DML, d, "upd", "200001", "1000", "500")
            mine_upd.append((time.perf_counter() - t0) * 1000)
            os.unlink(d)
        for _ in range(3):
            d = os.path.join(tmp, "t4.db")
            shutil.copy(SRC, d)
            cli(d, "BEGIN;\n" + "".join(
                f"INSERT INTO t(id,cat,val,n) VALUES ({200001+i},'cat{(200001+i)%90}',{1000.0+i},{(i%1000)+1});\n"
                for i in range(1000)) + "COMMIT;\n")
            # ten sam efekt: val = 5000+i, n = 500+(i%1000)+1
            stmts = "BEGIN;\n" + "".join(
                f"UPDATE t SET val={5000.0+i}, n={500+(i%1000)+1} WHERE id={200001+i};\n" for i in range(1000)
            ) + "COMMIT;\n"
            t0 = time.perf_counter()
            cli(d, stmts)
            theirs_upd.append((time.perf_counter() - t0) * 1000)
            os.unlink(d)
        print(f"\n    DELETE 5000 wierszy (best-of-3, taskset -c 0):")
        print(f"      StrataSQL: {min(mine_del):.0f} ms | sqlite3 CLI: {min(theirs_del):.0f} ms"
              f" | {min(mine_del)/min(theirs_del):.1f}×")
        print(f"    UPDATE 1000 wierszy (val + indeksowane n):")
        print(f"      StrataSQL: {min(mine_upd):.0f} ms | sqlite3 CLI: {min(theirs_upd):.0f} ms"
              f" | {min(mine_upd)/min(theirs_upd):.1f}×")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print(f"BLAD: {len(fails)} niepowodzeń: {', '.join(fails)}")
        return 1
    print("OK: etap 5.3 — wszystkie kontrole przeszły")
    return 0


if __name__ == "__main__":
    sys.exit(main())
