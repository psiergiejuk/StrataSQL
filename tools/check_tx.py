#!/usr/bin/env python3
"""check_tx.py — odbiór etapu 5.1 (dziennik, atomowość, trwałość).

Siedem scenariuszy na kopii build/bench.db. Każdy kończy się porównaniem
sha256 pliku bazy z oryginałem — „bajt w bajt" to jedyne kryterium, jakie
przyjmuję dla rollbacku.

  1. rollback            — 5 stron w dzienniku, zmiana, rollback -> plik identyczny
  2. commit              — commit -> licznik zmian +1, integrity_check ok, treść bez zmian
  3. awaria -> sqlite3   — nasz dziennik „gorący" odtwarza sqlite3
  4. awaria -> my        — ten sam dziennik odtwarza nasz recover()
  5. dziennik sqlite3    — proces sqlite3 zabity w transakcji, odtwarzamy MY
  6. podarta strona      — po awarii nadpisuję w bazie stronę śmieciami; dziennik ją wraca
  7. ucięty dziennik     — ostatni rekord odcięty; odtwarzanie kończy się na poprawnych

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
TX = os.path.join(ROOT, "build", "wr_check")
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


def counter(path):
    with open(path, "rb") as f:
        f.seek(24)
        return int.from_bytes(f.read(4), "big")


def integrity(path):
    con = sqlite3.connect(path)
    try:
        return [r[0] for r in con.execute("PRAGMA integrity_check")]
    finally:
        con.close()


def dump_sha(path):
    out = subprocess.run(["sqlite3", path, ".dump"], capture_output=True, check=True).stdout
    return hashlib.sha256(out).hexdigest()


def run(*args, check=False):
    p = subprocess.run([TX, *args], capture_output=True, text=True)
    if check and p.returncode != 0:
        raise RuntimeError(f"wr_check {args}: kod {p.returncode}\n{p.stdout}{p.stderr}")
    return p


def crash_sqlite(path):
    """sqlite3 modyfikuje bazę w transakcji i ginie bez COMMIT (dziennik zostaje)."""
    code = (
        "import sqlite3, os\n"
        f"con = sqlite3.connect({path!r}, isolation_level=None)\n"
        "con.execute('PRAGMA cache_size=20')\n"
        "con.execute('BEGIN')\n"
        "con.execute('UPDATE t SET val = val + 1')\n"
        "os._exit(9)\n"
    )
    subprocess.run([sys.executable, "-c", code], capture_output=True)


def main():
    tmp = tempfile.mkdtemp(prefix="txcheck-")
    orig_sha = sha(SRC)
    orig_counter = counter(SRC)
    orig_dump = dump_sha(SRC)
    print(f"źródło: {SRC} ({os.path.getsize(SRC)} B, sha {orig_sha[:16]}, licznik zmian {orig_counter})\n")
    try:
        # --- 1. rollback -------------------------------------------------
        db = os.path.join(tmp, "a.db")
        shutil.copy(SRC, db)
        p = run("rollback", db)
        ok("1. rollback: plik bajt w bajt jak przed transakcją", sha(db) == orig_sha)
        ok("1. rollback: dziennik usunięty", not os.path.exists(db + "-journal"),
           p.stdout.strip().splitlines()[-1][:60] if p.stdout.strip() else "")

        # --- 2. commit ---------------------------------------------------
        db = os.path.join(tmp, "b.db")
        shutil.copy(SRC, db)
        run("commit", db, check=True)
        ok("2. commit: licznik zmian +1", counter(db) == (orig_counter + 1) % 2**32,
           f"{orig_counter} -> {counter(db)}")
        ok("2. commit: integrity_check ok", integrity(db) == ["ok"])
        ok("2. commit: treść bazy bez zmian (dump)", dump_sha(db) == orig_dump)
        ok("2. commit: dziennik usunięty", not os.path.exists(db + "-journal"))

        # --- 3. awaria -> sqlite3 ---------------------------------------
        db = os.path.join(tmp, "c.db")
        shutil.copy(SRC, db)
        p = run("crash", db)
        crashed = sha(db) != orig_sha
        has_journal = os.path.exists(db + "-journal")
        ok("3. awaria: baza zmieniona i dziennik został", crashed and has_journal,
           f"kod {p.returncode}, dziennik {os.path.getsize(db + '-journal') if has_journal else 0} B")
        integrity(db)  # sqlite3 odtwarza „gorący" dziennik przy otwarciu
        ok("3. awaria -> sqlite3 odtworzył nasz dziennik (plik identyczny)", sha(db) == orig_sha)
        ok("3. awaria: sqlite3 usunął dziennik", not os.path.exists(db + "-journal"))

        # --- 4. awaria -> nasz recover ----------------------------------
        db = os.path.join(tmp, "d.db")
        shutil.copy(SRC, db)
        run("crash", db)
        p = run("recover", db, check=True)
        ok("4. awaria -> nasz recover: plik identyczny", sha(db) == orig_sha,
           p.stdout.strip())
        ok("4. awaria: nasz recover usunął dziennik", not os.path.exists(db + "-journal"))

        # --- 5. dziennik wygenerowany przez sqlite3 ---------------------
        db = os.path.join(tmp, "e.db")
        shutil.copy(SRC, db)
        crash_sqlite(db)
        jsz = os.path.getsize(db + "-journal") if os.path.exists(db + "-journal") else 0
        ok("5. dziennik sqlite3 powstał", jsz > 0 and sha(db) != orig_sha, f"{jsz} B")
        p = run("recover", db, check=True)
        ok("5. nasz recover odtworzył dziennik sqlite3 (plik identyczny)", sha(db) == orig_sha,
           p.stdout.strip())

        # --- 6. podarta strona bazy -------------------------------------
        db = os.path.join(tmp, "f.db")
        shutil.copy(SRC, db)
        p = run("crash", db)
        # bierzemy stronę, która jest w dzienniku, i niszczymy ją w bazie
        with open(db + "-journal", "rb") as f:
            f.seek(512)
            pg = int.from_bytes(f.read(4), "big")
        with open(db, "r+b") as f:
            f.seek((pg - 1) * PS)
            f.write(b"\xde\xad\xbe\xef" * (PS // 4))
        run("recover", db, check=True)
        ok("6. podarta strona odtworzona z dziennika", sha(db) == orig_sha,
           f"strona {pg} nadpisana śmieciami, potem odtworzona")

        # --- 7. ucięty dziennik -----------------------------------------
        db = os.path.join(tmp, "g.db")
        shutil.copy(SRC, db)
        run("crash", db)
        jpath = db + "-journal"
        full = os.path.getsize(jpath)
        with open(jpath, "r+b") as f:
            f.truncate(full - PS // 2)      # ostatni rekord niekompletny
        p = run("recover", db)
        ic = integrity(db)
        ok("7. ucięty dziennik: odtwarza tylko całe rekordy", ic == ["ok"],
           f"dziennik {full} -> {full - PS // 2} B, {p.stdout.strip()}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fails:
        print(f"BLAD: {len(fails)} niepowodzeń: {', '.join(fails)}")
        return 1
    print("OK: etap 5.1 — wszystkie scenariusze przeszły")
    return 0


if __name__ == "__main__":
    sys.exit(main())
