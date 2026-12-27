#!/usr/bin/env python3
"""Generator bazy testowej dla StrataSQL.

Schemat: t(id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER) + indeks idx_n(n).
Domyślnie 200 000 wierszy, seed 42 (wyniki w docs/PROGRESS.md są z tego seeda).

    python3 tools/gen.py [--out build/bench.db] [--rows 200000] [--seed 42]
"""
import argparse
import os
import random
import sqlite3


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="build/bench.db")
    ap.add_argument("--rows", type=int, default=200000)
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    if os.path.exists(args.out):
        os.remove(args.out)

    random.seed(args.seed)
    con = sqlite3.connect(args.out)
    con.execute("PRAGMA journal_mode=OFF")
    con.execute("PRAGMA synchronous=OFF")
    con.execute("CREATE TABLE t(id INTEGER PRIMARY KEY, cat TEXT, val REAL, n INTEGER)")
    con.execute("CREATE INDEX idx_n ON t(n)")
    rows = [
        (i + 1, "cat%d" % (i % 90), random.uniform(0.0, 1000.0), random.randint(1, 1000))
        for i in range(args.rows)
    ]
    con.executemany("INSERT INTO t VALUES (?,?,?,?)", rows)
    con.commit()
    con.execute("ANALYZE")
    con.commit()
    con.close()
    print("db: %s  %d B  %d wierszy  seed=%d" % (args.out, os.path.getsize(args.out), args.rows, args.seed))


if __name__ == "__main__":
    main()
