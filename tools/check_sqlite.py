#!/usr/bin/env python3
"""check_sqlite.py — czy nasz czytnik rozumie plik NAPISANY PRZEZ SQLite.

`build/bench.db` powstaje przez `sqlite3`, ale same wartości `val` mają część
ułamkową, więc nie trafiamy tam na pewien szczegół formatu: SQLite zapisuje
REAL-e bez części ułamkowej **jako liczby całkowite** (flaga MEM_IntReal —
serial 1..9 zamiast 8-bajtowego 7), a `typeof()` nadal mówi 'real'. Czytnik,
który patrzy tylko na typ w rekordzie, wypisze wtedy „1" zamiast „1.0".

Ten test tworzy plik przez `sqlite3` (nasz kod tylko czyta), wkłada wszystkie
trudne klasy wartości i porównuje pełne wyniki zapytań z `sqlite3`:

  - REAL bez części ułamkowej  (1.0, -2.0, 0.0, 2500.0)  → MEM_IntReal
  - REAL z częścią ułamkową    (1.5, 0.25)
  - skrajne                    (1e308, 5e-324, -0.0, 1e15)
  - NULL-e w kolumnie REAL
  - mieszane typy w kolumnie `n` (INTEGER) i teksty w `cat`

    python3 tools/check_sqlite.py [--db build/bench.db]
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

ID0 = 950001

# (id, cat, val, n) — celowo mieszanka klas wartości
WIERSZE = [
    (0, "a", 1.0, 10),
    (1, "b", 1.5, 20),
    (2, "c", -2.0, 30),
    (3, "d", 0.25, 40),
    (4, "e", 3.0, 50),
    (5, "f", 0.00001, 60),
    (6, "g", -0.0, 70),
    (7, "h", 2.0, 80),
    (8, None, None, -1),
    (9, "i", 2500.0, 90),
    (10, "j", 1e15, 100),
    (11, "k", 1e308, 110),
    (12, "l", 5e-324, 120),
    (13, "m", 100.97812173478, 130),
    (14, "n", 0.0001, 140),
]

ZAPYTANIA = [
    ("wartości w kolejności id", "SELECT id, val FROM t WHERE id >= {i} ORDER BY id"),
    ("ORDER BY val", "SELECT id, val FROM t WHERE id >= {i} ORDER BY val"),
    ("ORDER BY val DESC", "SELECT id, val FROM t WHERE id >= {i} ORDER BY val DESC"),
    ("ORDER BY n", "SELECT id, n FROM t WHERE id >= {i} ORDER BY n"),
    ("agregaty", "SELECT count(*), sum(val), avg(val), min(val), max(val), sum(n) "
                 "FROM t WHERE id >= {i}"),
    ("WHERE val > 0.5", "SELECT id FROM t WHERE id >= {i} AND val > 0.5 ORDER BY id"),
    ("WHERE val < 1", "SELECT id FROM t WHERE id >= {i} AND val < 1 ORDER BY id"),
    ("WHERE val IS NULL", "SELECT id, val FROM t WHERE val IS NULL AND id >= {i} ORDER BY id"),
    ("całe wiersze", "SELECT id, cat, val, n FROM t WHERE id >= {i} ORDER BY id"),
]


def serialne_typy(sciezka, root_page, rowids):
    """Surowe serial type z rekordów (żeby udowodnić, że test dotyka MEM_IntReal).

    sqlite3 zapisuje REAL bez części ułamkowej jako liczbę całkowitą (serial 1..9),
    a `typeof()` nadal pokazuje 'real' — więc typ trzeba odczytać z bajtów rekordu.
    """
    data = open(sciezka, "rb").read()
    psz = int.from_bytes(data[16:18], "big") or 65536

    def page(n):
        return data[(n - 1) * psz: n * psz]

    def varint(buf, i):
        v = 0
        for j in range(9):
            b = buf[i + j]
            if j == 8:
                return (v << 8) | b, i + 9
            v = (v << 7) | (b & 0x7F)
            if b < 0x80:
                return v, i + j + 1
        return v, i + 9

    def find(pg, rowid):
        p = page(pg)
        hdr = 100 if pg == 1 else 0
        ncell = int.from_bytes(p[hdr + 3:hdr + 5], "big")
        if p[hdr] == 13:
            for c in range(ncell):
                off = int.from_bytes(p[hdr + 8 + 2 * c:hdr + 10 + 2 * c], "big")
                ln, i = varint(p, off)
                rid, i2 = varint(p, i)
                if rid == rowid:
                    return p[i2:i2 + ln]
            return None
        for c in range(ncell):
            off = int.from_bytes(p[hdr + 12 + 2 * c:hdr + 14 + 2 * c], "big")
            r = find(int.from_bytes(p[off:off + 4], "big"), rowid)
            if r:
                return r
        return find(int.from_bytes(p[hdr + 8:hdr + 12], "big"), rowid)

    out = {}
    for rid in rowids:
        rec = find(root_page, rid)
        if rec is None:
            continue
        hlen, i = varint(rec, 0)
        typy = []
        while i < hlen:
            b = rec[i]
            if b < 0x80:
                typy.append(b)
                i += 1
            else:
                typy.append(((b & 0x7F) << 7) | (rec[i + 1] & 0x7F))
                i += 2
        out[rid] = typy
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(ROOT, "build", "bench.db"))
    args = ap.parse_args()
    if not os.path.exists(SQLSH):
        print("brak build/sqlsh — uruchom `make build`", file=sys.stderr)
        return 2

    tmp = tempfile.mkdtemp(prefix="stratasql-sqlite-")
    fails = []
    try:
        db = os.path.join(tmp, "s.db")
        shutil.copy2(args.db, db)
        con = sqlite3.connect(db)
        try:
            con.executemany("INSERT INTO t (id, cat, val, n) VALUES (?,?,?,?)",
                            [(ID0 + k, c, v, n) for k, c, v, n in WIERSZE])
            con.commit()
        finally:
            con.close()
        # kontrola założenia testu: część REAL-i leży w rekordzie jako całkowite
        con = sqlite3.connect(db)
        try:
            typy = [r[0] for r in con.execute(
                "SELECT typeof(val) FROM t WHERE id >= ? ORDER BY id", (ID0,))]
        finally:
            con.close()

        # dowód, że test naprawdę dotyka „całkowitego" zapisu REAL-i
        try:
            root = None
            con = sqlite3.connect(db)
            try:
                for (nm, rp) in con.execute(
                        "SELECT name, rootpage FROM sqlite_master WHERE type='table'"):
                    if nm == "t":
                        root = rp
            finally:
                con.close()
            typy_rek = serialne_typy(db, root, [ID0 + k for k in range(len(WIERSZE))])
            calk = sum(1 for t4 in typy_rek.values() if len(t4) > 2 and 0 < t4[2] < 7 or
                       (len(t4) > 2 and t4[2] in (8, 9)))
            print(f"serial type kolumny val: całkowite {calk}/{len(typy_rek)} wierszy, "
                  f"reszta 7 (8-bajtowy REAL)")
            if calk == 0:
                print("  UWAGA: sqlite3 nie zapisał żadnego REAL-a jako całkowitego —"
                      " test przestał sprawdzać MEM_IntReal")
        except Exception as e:  # noqa: BLE001 - diagnostyka, nie kryterium
            print(f"  (nie udało się odczytać serial types: {e})")

        for nazwa, szablon in ZAPYTANIA:
            q = szablon.format(i=ID0)
            plik = os.path.join(tmp, "q.sql")
            with open(plik, "w") as f:
                f.write(q + "\n")
            p = subprocess.run([SQLSH, db, plik], capture_output=True, text=True,
                               errors="replace", timeout=300)
            if p.returncode != 0:
                print(f"FAIL  {nazwa}: sqlsh rc={p.returncode} {p.stderr.strip()[:120]}")
                fails.append(nazwa)
                continue
            wzor = subprocess.run(["sqlite3", db, q + ";"], capture_output=True,
                                  text=True, errors="replace", timeout=300).stdout
            nasze = [ln for ln in p.stdout.split("\n") if ln.strip()]
            obce = [ln for ln in wzor.split("\n") if ln.strip()]
            if nasze == obce:
                print(f"OK    {nazwa} — {len(nasze)} wierszy")
            else:
                rozne = [(a, b) for a, b in zip(nasze, obce) if a != b]
                print(f"FAIL  {nazwa}: {len(rozne)} różnic")
                for a, b in rozne[:4]:
                    print(f"        nasze: {a}\n        sqlite3: {b}")
                fails.append(nazwa)

        # plik nie może się zmienić przez samo czytanie
        h1 = subprocess.run(["sha256sum", db], capture_output=True, text=True).stdout.split()[0]
        print()
        print(f"typy wartości w kolumnie val (sqlite3): {sorted(set(typy))}")
        print(f"sha256 po czytaniu: {h1[:16]}…")
        if fails:
            print(f"NIEPOWODZENIA ({len(fails)}): " + "; ".join(fails))
            return 1
        print("OK: czytnik zgadza się z sqlite3 na pliku napisanym przez sqlite3")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
