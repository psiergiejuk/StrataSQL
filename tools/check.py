#!/usr/bin/env python3
"""Porownuje wyniki StrataSQL i sqlite3 dla tego samego podzbioru SQL.

Kolejnosc wierszy porownywana jako multizbior (ORDER BY z remisami), liczby
z tolerancja 1e-5 (format 6 miejsc po przecinku), teksty dokladnie.

    python3 tools/check.py [--bin build/q] [--db build/bench.db]
"""
import argparse
import sqlite3
import subprocess
import sys

QUERIES = [
    "SELECT * FROM t LIMIT 3",
    "SELECT cat, n FROM t WHERE n > 990 ORDER BY rowid LIMIT 5",
    "SELECT count(*), sum(val), sum(n) FROM t WHERE n > 500",
    "SELECT cat, val FROM t WHERE cat = 'cat7' LIMIT 4",
    "SELECT id, n FROM t WHERE n >= 999 ORDER BY n DESC",
    "SELECT min(n), max(n), avg(n) FROM t",
    "SELECT id, cat FROM t WHERE id >= 199998",
    "SELECT id, val FROM t ORDER BY val DESC LIMIT 3",
    "SELECT cat, count(*), sum(n) FROM t WHERE n >= 995 GROUP BY cat",
    "SELECT cat, min(val), max(val) FROM t GROUP BY cat",
    "SELECT id, cat FROM t WHERE n >= 995 ORDER BY cat",
    "SELECT id, cat FROM t WHERE n >= 998 ORDER BY cat DESC",
    "SELECT id, val FROM t ORDER BY val ASC LIMIT 3",
    "SELECT cat, n FROM t WHERE n >= 999 ORDER BY n",
    "SELECT cat, n FROM t WHERE n >= 999 ORDER BY n DESC",
    "SELECT cat, count(*), sum(n), min(n), max(n), avg(n) FROM t GROUP BY cat",
    "SELECT n, count(*), sum(val) FROM t GROUP BY n",
    "SELECT id, name FROM t WHERE id >= 199998",   # blad: nie ma kolumny name
]


def norm(cell):
    if cell is None or cell == "":
        return None
    try:
        return ("i", int(cell))
    except ValueError:
        try:
            return ("f", float(cell))
        except ValueError:
            return ("s", cell)


def same_row(a, b):
    if len(a) != len(b):
        return False
    for x, y in zip(a, b):
        if x is None or y is None:
            if x is not y:
                return False
            continue
        if x[0] != y[0]:
            return False
        if x[0] == "f":
            if abs(x[1] - y[1]) > 1e-5 * max(1.0, abs(x[1]), abs(y[1])) + 1e-9:
                return False
        elif x[1] != y[1]:
            return False
    return True


def same_set(a, b):
    if len(a) != len(b):
        return False
    rest = list(b)
    for row in a:
        for i, other in enumerate(rest):
            if same_row(row, other):
                rest.pop(i)
                break
        else:
            return False
    return True


def parse_rows(text):
    return [tuple(norm(c) for c in ln.split("|")) for ln in text.strip().split("\n") if ln.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin", default="build/q")
    ap.add_argument("--db", default="build/bench.db")
    ap.add_argument("--cpu", default="0")
    args = ap.parse_args()

    # baza musi trafić do OBU stron — bez tego porównujemy sqlite3 na innej bazie
    # niż czyta StrataSQL (błąd utajony od etapu 2, wyszedł dopiero przy check-ins)
    out = subprocess.run(["taskset", "-c", args.cpu, args.bin, args.db], capture_output=True, text=True).stdout
    blocks, cur = {}, None
    for ln in out.split("\n"):
        if ln.startswith("# "):
            cur = ln[2:].strip()
            blocks[cur] = []
        elif ln.startswith("ERR"):
            blocks[cur] = [("ERR", ln)]
        elif cur and ln.strip():
            blocks[cur].append(ln)

    ok = bad = 0
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    for q in QUERIES:
        got = blocks.get(q)
        if got is None:
            print(f"BRAK  {q}")
            bad += 1
            continue
        try:
            exp = con.execute(q).fetchall()
        except sqlite3.Error:
            if got and got[0][0] == "ERR":
                print(f"OK*   {q}  (obie strony zglaszaja blad)")
                ok += 1
            else:
                print(f"FAIL  {q}  (sqlite zglasza blad, StrataSQL nie)")
                bad += 1
            continue
        got_rows = parse_rows("\n".join(got))
        exp_rows = [tuple(norm(None if c is None else str(c)) for c in r) for r in exp]
        if same_set(got_rows, exp_rows):
            print(f"OK    {q}  ({len(exp_rows)} wierszy)")
            ok += 1
        else:
            print(f"FAIL  {q}")
            print(f"      strata: {got_rows[:3]}")
            print(f"      sqlite: {exp_rows[:3]}")
            print(f"      liczba wierszy: strata={len(got_rows)} sqlite={len(exp_rows)}")
            bad += 1
    print(f"\n{ok} OK, {bad} FAIL")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
