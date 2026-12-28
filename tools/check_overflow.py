#!/usr/bin/env python3
"""Etap 6: overflow pages, długi TEXT, BLOB.

Rekord większy niż strona leży częścią w komórce, a resztą w łańcuchu stron
overflow (pierwsze 4 B strony to numer następnej). Ten test buduje bazę
sqlite3 z wartościami od 10 B do 100 kB (tekst i BLOB) i porównuje wynik
StrataSQL z sqlite3.

Czego pilnuje:
  * lokalna porcja payloadu liczy się dzielnikiem `usableSize-4` (nie
    `maxLocal-4`) — ze złym dzielnikiem wskaźnik overflow czytany był 3 B obok;
  * typy serial w nagłówku rekordu to PEŁNE varinty (kolumna >= 8192 B ma typ
    trzebajtowy — czytanie dwóch bajtów rozjeżdżało cały rekord);
  * tekst i BLOB są wypisywane w całości (nie ucinane do 256 B);
  * sortowanie i GROUP BY przy rekordach z overflow: sortownik nie może trzymać
    wskaźnika do wspólnego bufora `_ofb` (drugi wiersz nadpisałby pierwszy), więc
    dla takich wierszy zapisuje sam rowid i wraca po rekord kursorem.
"""
import argparse
import os
import random
import sqlite3
import subprocess
import sys
import tempfile

# (zapytanie, porównuj jako multizbiór wierszy?)
QUERIES = [
    ("SELECT count(*), sum(n) FROM t", False),
    ("SELECT min(n), max(n) FROM t", False),
    ("SELECT id, n FROM t WHERE n > 900", True),
    ("SELECT cat, n FROM t WHERE n >= 990 ORDER BY n", False),
    ("SELECT id, cat FROM t WHERE id >= 299", True),
    ("SELECT id, n FROM t ORDER BY id DESC LIMIT 5", False),
    ("SELECT cat FROM t WHERE id = 301", False),     # 100 kB tekst
    ("SELECT cat FROM t WHERE id = 305", False),     # BLOB
    ("SELECT val, n FROM t WHERE n = 7", True),
    # sortowanie rekordów z overflow: klucz tekstowy kopiowany do areny, wiersz
    # wczytywany ponownie po rowid. Od etapu 10 klucz niesie KLASĘ wartości, więc
    # BLOB (wiersz 305) sortuje się PO tekście — tak jak w sqlite3.
    ("SELECT id FROM t ORDER BY cat", False),
    ("SELECT id FROM t ORDER BY cat DESC LIMIT 3", False),
    ("SELECT id, cat FROM t WHERE id >= 300 ORDER BY cat", False),
    # etap 10: DISTINCT i GROUP BY rozróżniają TEXT od BLOB-a o tych samych bajtach
    ("SELECT count(DISTINCT cat) FROM t", False),
    ("SELECT cat, count(*) FROM t WHERE id >= 300 GROUP BY cat", True),
    # GROUP BY po kolumnie w tabeli z długimi rekordami (bez HAVING/LIMIT — te
    # jeszcze nieobsługiwane, sprawdzane osobno w check_refuse)
    ("SELECT count(*), min(n), max(n), sum(n) FROM t WHERE id > 300", False),
    ("SELECT n, count(*) FROM t GROUP BY n", True),
    # etap 7 na długich rekordach: LIKE po całej wartości, IN, DISTINCT
    ("SELECT count(*) FROM t WHERE cat LIKE 'k000%'", False),
    ("SELECT count(*) FROM t WHERE cat LIKE 'K000%'", False),
    ("SELECT count(*) FROM t WHERE n IN (7, 9, 1000)", False),
    ("SELECT DISTINCT n FROM t WHERE n < 12", True),
    # etap 8: HAVING na tabeli z rekordami w stronach overflow
    ("SELECT n, count(*) FROM t GROUP BY n HAVING count(*) > 2", False),
]

# Porównanie tekstów dłuższych niż 256 B: literał o wspólnym prefiksie 300 B,
# różniący się dopiero na końcu (dawniej porównanie kończyło się na 256 B).
_LIT = "'k000" + "x" * 300 + "y'"
QUERIES += [
    ("SELECT count(*) FROM t WHERE cat < %s" % _LIT, False),
    ("SELECT count(*) FROM t WHERE cat > %s" % _LIT, False),
    ("SELECT count(*) FROM t WHERE cat = %s" % _LIT, False),
]


def build(path):
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER)")
    con.execute("CREATE INDEX idx_n ON t(n)")
    rnd = random.Random(7)
    rows = []
    for i in range(1, 301):
        ln = rnd.choice([10, 100, 1000, 4000, 9000])
        rows.append((i, "k%03d" % (i % 50) + "x" * ln, round(rnd.random() * 1000, 6), rnd.randint(1, 1000)))
    rows.append((301, "z" * 100000, 1.25, 7))
    rows.append((302, "y" * 65536, 2.5, 8))
    rows.append((303, "w" * 8191, 3.75, 9))
    rows.append((304, "v" * 8192, 4.5, 10))       # dokładnie na granicy typów 2/3-bajtowych
    rows.append((305, b"B" * 3000, 5.5, 11))      # BLOB
    con.executemany("INSERT INTO t VALUES (?,?,?,?)", rows)
    con.commit()
    con.close()


def run_ours(bin_path, db, query):
    r = subprocess.run([bin_path, db], input=query + ";\n", capture_output=True, text=True, errors="replace")
    return r.returncode, r.stdout


def norm_rows(text, blob):
    out = []
    for ln in text.split("\n"):
        if not ln:
            continue
        out.append(ln)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default="build/sqlsh")
    ap.add_argument("--db", default="")
    args = ap.parse_args()
    if not os.path.exists(args.bin):
        print("brak %s — zrob `make build`" % args.bin)
        return 2

    bad = 0
    with tempfile.TemporaryDirectory() as td:
        base = os.path.join(td, "of.db")
        build(base)
        con = sqlite3.connect(base)
        for q, as_set in QUERIES:
            db = os.path.join(td, "work.db")
            for f in (db, db + "-journal"):
                if os.path.exists(f):
                    os.unlink(f)
            subprocess.run(["cp", base, db], check=True)
            rc, out = run_ours(args.bin, db, q)
            ours = [ln for ln in out.split("\n") if ln != ""]
            if rc != 0:
                print("FAIL  %-52s rc=%d: %s" % (q, rc, out.strip()[:80]))
                bad += 1
                continue
            exp = con.execute(q).fetchall()
            exp = ["|".join("" if c is None else (c.decode("utf-8", "replace") if isinstance(c, bytes) else
                                                  (repr(c) if isinstance(c, float) else str(c))) for c in row)
                   for row in exp]
            got = [ln for ln in ours if not ln.startswith("ERR")]
            if as_set:
                same = sorted(got) == sorted(exp)
            else:
                same = got == exp
            if not same:
                print("FAIL  %s" % q)
                print("      nasze  : %s" % str(got[:3])[:120])
                print("      sqlite3: %s" % str(exp[:3])[:120])
                bad += 1
            else:
                print("ok    %s" % q[:100])

        # GROUP BY z agregatem po kolumnie z długim tekstem: grupy muszą się zgadzać
        db = os.path.join(td, "work2.db")
        subprocess.run(["cp", base, db], check=True)
        rc, out = run_ours(args.bin, db, "SELECT count(*), min(n), max(n), sum(n) FROM t WHERE id > 300")
        got = sorted(ln for ln in out.split("\n") if ln and not ln.startswith("ERR"))
        exp = sorted("|".join(str(c) for c in r) for r in con.execute(
            "SELECT count(*), min(n), max(n), sum(n) FROM t WHERE id > 300"))
        if rc != 0 or got != exp:
            print("FAIL  agregaty na długich rekordach: rc=%d %s vs %s" % (rc, got[:2], exp[:2]))
            bad += 1
        else:
            print("ok    agregaty (sum/min/max) na rekordach z overflow")

        con.close()

    total = len(QUERIES) + 1
    print("---")
    print("%d/%d OK" % (total - bad, total))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
