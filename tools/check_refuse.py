#!/usr/bin/env python3
"""Etap 5.7: jawne odmowy.

Nasz zapis jest wyspecjalizowany: tabela `t` (id, cat, val, n) i JEDEN indeks
`idx_n(n)`. Każda inna konstrukcja w bazie oznacza, że po naszym zapisie
sqlite3 zobaczyłby bazę rozjechaną (np. indeks UNIQUE bez nowych wierszy).
Ten test buduje po jednej bazie z każdą taką konstrukcją i sprawdza, że
`sqlsh` **odmawia otwarcia do zapisu** z konkretnym komunikatem — i że zwykłej
bazy (t + idx_n) nie odrzuca.
"""
import os
import sqlite3
import subprocess
import sys
import tempfile

SQLSH = os.environ.get("SQLSH", "./build/sqlsh")

BASE = "CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER);"
IDX = "CREATE INDEX idx_n ON t(n);"

# (nazwa, [instrukcje SQL], oczekiwany fragment komunikatu)
CASES = [
    ("zwykla baza (t + idx_n)", [BASE, IDX], None),
    ("WAL", [BASE, IDX, "PRAGMA journal_mode=WAL;"], "WAL"),
    ("WITHOUT ROWID",
     ["CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER) WITHOUT ROWID;", IDX],
     "WITHOUT ROWID"),
    ("UNIQUE w tabeli", ["CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER UNIQUE);", IDX],
     "UNIQUE w definicji"),
    ("CHECK", ["CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER CHECK (n >= 0));", IDX],
     "CHECK"),
    ("FOREIGN KEY",
     ["CREATE TABLE u (x INTEGER PRIMARY KEY);",
      "CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT REFERENCES u(x), val REAL, n INTEGER);", IDX],
     "klucz obcy"),
    ("COLLATE", ["CREATE TABLE t (id INTEGER PRIMARY KEY, cat TEXT COLLATE NOCASE, val REAL, n INTEGER);", IDX],
     "COLLATE"),
    ("AUTOINCREMENT",
     ["CREATE TABLE t (id INTEGER PRIMARY KEY AUTOINCREMENT, cat TEXT, val REAL, n INTEGER);", IDX],
     "AUTOINCREMENT"),
    ("dodatkowy indeks", [BASE, IDX, "CREATE INDEX idx_cat ON t(cat);"], "dodatkowy indeks"),
    ("trigger", [BASE, IDX, "CREATE TRIGGER tr AFTER INSERT ON t BEGIN UPDATE t SET n = 0 WHERE 0; END;"],
     "trigger"),
    ("indeks wielokolumnowy", [BASE, "CREATE INDEX idx_n ON t(n, cat);"], "wielokolumnowy"),
]


def build(path, stmts):
    con = sqlite3.connect(path)
    for s in stmts:
        con.execute(s)
    con.commit()
    con.close()


def main():
    if not os.path.exists(SQLSH):
        print("brak %s — zrob `make build`" % SQLSH)
        return 2
    bad = 0
    with tempfile.TemporaryDirectory() as td:
        for name, stmts, want in CASES:
            db = os.path.join(td, "case.db")
            for f in (db, db + "-journal"):
                if os.path.exists(f):
                    os.unlink(f)
            build(db, stmts)
            r = subprocess.run([SQLSH, db], input="", capture_output=True, text=True, errors="replace")
            out = (r.stdout or "") + (r.stderr or "")
            if want is None:
                if r.returncode != 0:
                    print("FAIL %-24s oczekiwano zgody, jest rc=%d: %s" % (name, r.returncode, out.strip()))
                    bad += 1
                else:
                    print("ok   %-24s przyjeta" % name)
            else:
                if r.returncode != 2 or want not in out:
                    print("FAIL %-24s rc=%d, brak %r w: %s" % (name, r.returncode, want, out.strip()))
                    bad += 1
                else:
                    print("ok   %-24s odmowa: %s" % (name, out.strip().splitlines()[0]))
    print("---")
    print("%d/%d OK" % (len(CASES) - bad, len(CASES)))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
