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
    # `!=` to w SQLite to samo co `<>`; wcześniej tokenizer nie znał `!`
    "SELECT count(*) FROM t WHERE id != 5",
    "SELECT count(*) FROM t WHERE id <> 5",
    "SELECT id, n FROM t WHERE n != 999 ORDER BY id DESC LIMIT 4",
    # ORDER BY rowid/id DESC: wcześniej wynik szedł rosnąco (cicho błędny)
    "SELECT id FROM t ORDER BY id DESC LIMIT 4",
    "SELECT id FROM t ORDER BY rowid DESC LIMIT 4",
    # etap 7: DISTINCT, IN, LIKE 'prefiks%', LIMIT n OFFSET m, LIMIT przy GROUP BY
    "SELECT id FROM t ORDER BY id LIMIT 3 OFFSET 2",
    "SELECT id FROM t ORDER BY id DESC LIMIT 2, 3",
    "SELECT DISTINCT cat FROM t ORDER BY cat",
    "SELECT DISTINCT n FROM t WHERE n >= 995",
    "SELECT DISTINCT cat, n FROM t WHERE n >= 999 ORDER BY n",
    "SELECT DISTINCT val FROM t WHERE n >= 999 ORDER BY val DESC LIMIT 5",
    "SELECT count(*) FROM t WHERE n IN (995, 996, 1000)",
    "SELECT id, n FROM t WHERE id IN (1, 5, 199999) ORDER BY id",
    "SELECT cat, count(*) FROM t WHERE cat IN ('cat1', 'cat2') GROUP BY cat",
    "SELECT cat, count(*) FROM t WHERE cat LIKE 'cat1%' GROUP BY cat",
    "SELECT count(*) FROM t WHERE cat NOT LIKE 'cat1%'",
    "SELECT n, count(*) FROM t WHERE n >= 995 GROUP BY n LIMIT 3",
    "SELECT n, count(*) FROM t WHERE n >= 995 GROUP BY n LIMIT 2 OFFSET 1",
    # etap 8: HAVING — warunki na agregatach (także agregat nieobecny w SELECT)
    "SELECT cat, count(*) FROM t GROUP BY cat HAVING count(*) > 2222",
    "SELECT cat FROM t GROUP BY cat HAVING count(n) > 2222",
    "SELECT cat, sum(n) FROM t GROUP BY cat HAVING sum(n) > 1110000",
    "SELECT cat, avg(val) FROM t GROUP BY cat HAVING avg(val) > 500",
    "SELECT n, count(*) FROM t WHERE n >= 995 GROUP BY n HAVING count(*) > 210 LIMIT 2",
    "SELECT cat, min(n), max(n) FROM t GROUP BY cat HAVING max(n) >= 1000 AND min(n) < 5",
    "SELECT count(*) FROM t HAVING count(*) > 5",
    "SELECT count(*) FROM t HAVING count(*) > 500000",
    "SELECT cat, count(*), sum(n), min(n), max(n), avg(n) FROM t GROUP BY cat HAVING min(n) < 3",
    # etap 9: pełny LIKE (% i _ w środku wzorca), BETWEEN, DISTINCT w agregacie, LIMIT -1
    "SELECT count(*) FROM t WHERE cat LIKE 'cat1_0'",
    "SELECT count(*) FROM t WHERE cat LIKE '%at12'",
    "SELECT count(*) FROM t WHERE cat LIKE 'c%t1%'",
    "SELECT count(*) FROM t WHERE cat LIKE '%'",
    "SELECT count(*) FROM t WHERE cat LIKE 'CAT9%'",
    "SELECT count(*) FROM t WHERE n BETWEEN 995 AND 999",
    "SELECT id FROM t WHERE n BETWEEN 999 AND 1000 ORDER BY id LIMIT 3",
    "SELECT count(*) FROM t WHERE n >= 995 AND n BETWEEN 996 AND 997",
    "SELECT count(*) FROM t WHERE cat BETWEEN 'cat1' AND 'cat2'",
    "SELECT count(DISTINCT cat) FROM t",
    "SELECT sum(DISTINCT n), count(DISTINCT n) FROM t",
    "SELECT count(*), count(DISTINCT cat), count(DISTINCT n) FROM t",
    "SELECT count(DISTINCT val) FROM t WHERE n >= 995",
    "SELECT cat, count(DISTINCT n) FROM t GROUP BY cat",
    "SELECT cat, sum(DISTINCT n) FROM t GROUP BY cat HAVING count(*) > 2222",
    "SELECT id FROM t ORDER BY id LIMIT -1 OFFSET 199997",
    # GROUP BY po TEKŚCIE + ORDER BY: wcześniej grupy szły w porządku skrótu FNV
    "SELECT cat, count(*) FROM t GROUP BY cat ORDER BY cat LIMIT 3 OFFSET 87",
    # etap 10: min/max na kolumnie TEKSTOWEJ (porządek leksykograficzny po całej
    # wartości, liczba < TEXT < BLOB) — wcześniej jawna odmowa
    "SELECT min(cat), max(cat) FROM t",
    "SELECT min(cat) FROM t",
    "SELECT max(cat) FROM t",
    "SELECT cat, max(cat) FROM t GROUP BY cat",
    "SELECT cat, min(cat) FROM t GROUP BY cat ORDER BY cat LIMIT 3",
    "SELECT n, min(cat), max(cat), count(*) FROM t GROUP BY n ORDER BY n LIMIT 4",
    "SELECT count(DISTINCT cat), min(cat), max(cat) FROM t WHERE n >= 900",
    "SELECT min(cat), sum(n) FROM t WHERE n BETWEEN 900 AND 950",
    # etap 11: NOT BETWEEN, LIKE ... ESCAPE, ORDER BY <numer>, ORDER BY <agregat>
    "SELECT count(*) FROM t WHERE n NOT BETWEEN 1 AND 990",
    "SELECT id FROM t WHERE n NOT BETWEEN 995 AND 999 ORDER BY id LIMIT 4",
    "SELECT count(*) FROM t WHERE cat NOT BETWEEN 'cat1' AND 'cat2'",
    "SELECT count(*) FROM t WHERE cat LIKE '%!_%' ESCAPE '!'",
    "SELECT count(*) FROM t WHERE cat LIKE 'cat1!0' ESCAPE '!'",
    "SELECT count(*) FROM t WHERE cat LIKE 'cat1_0' ESCAPE '!'",
    "SELECT DISTINCT n FROM t ORDER BY 1 DESC LIMIT 5",
    "SELECT DISTINCT cat FROM t ORDER BY 1 LIMIT 3",
    "SELECT cat, sum(n) FROM t GROUP BY cat ORDER BY sum(n) DESC LIMIT 4",
    "SELECT cat, avg(val) FROM t GROUP BY cat ORDER BY avg(val) DESC LIMIT 3",
    "SELECT cat, count(*) FROM t GROUP BY cat ORDER BY count(*) DESC",
    "SELECT cat, count(*) FROM t GROUP BY cat ORDER BY 2 DESC",
    "SELECT cat FROM t GROUP BY cat ORDER BY count(*) DESC",
]


# Zapytania, w których StrataSQL ma JAWNIE odmówić, a sqlite3 liczy — porównanie
# „czy wynik jest ten sam" nie ma tu sensu, ale cicha bzdura (0 zamiast tekstu)
# jest gorsza niż komunikat, więc pilnujemy, że odmowa nie zniknęła.
EXPECT_ERR = [
    # etap 10: min/max na tekście DZIAŁA, ale sum/avg nadal odrzucamy (liczyłyby 0),
    # a HAVING porównuje agregat z liczbą — min(cat) > 5 nie ma sensu
    "SELECT sum(cat) FROM t",
    "SELECT avg(cat) FROM t",
    "SELECT cat FROM t GROUP BY cat HAVING min(cat) > 5",
    "SELECT count(DISTINCT *) FROM t",
    "SELECT count(*) FROM t WHERE cat LIKE 'c%t1' ESCAPE 'xy'",    # ESCAPE musi być 1 znakiem
    "SELECT cat FROM t GROUP BY cat ORDER BY 2 DESC LIMIT 1",      # numer spoza projekcji
]

# Tu kolejność wierszy MUSI się zgadzać co do wiersza (pełny porządek w sqlite3),
# bo wynik jest posortowany deterministycznie — a to właśnie ta ścieżka się myliła
# (grupy po tekście w porządku skrótu zamiast leksykograficznego).
STRICT_ORDER = [
    "SELECT cat, count(*) FROM t GROUP BY cat ORDER BY cat LIMIT 3 OFFSET 87",
    "SELECT cat, count(*) FROM t GROUP BY cat ORDER BY cat DESC LIMIT 4",
    "SELECT cat, min(cat) FROM t GROUP BY cat ORDER BY cat LIMIT 3",
    "SELECT n, min(cat), max(cat), count(*) FROM t GROUP BY n ORDER BY n LIMIT 4",
    "SELECT id, n FROM t WHERE n BETWEEN 998 AND 999 ORDER BY n DESC LIMIT 3",
    "SELECT id, n FROM t WHERE n <= 999 ORDER BY n DESC LIMIT 3",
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
    out = subprocess.run(["taskset", "-c", args.cpu, args.bin, args.db], capture_output=True, text=True, errors="replace").stdout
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
    for q in EXPECT_ERR + QUERIES:
        got = blocks.get(q)
        if q in EXPECT_ERR:
            if got and got[0][0] == "ERR":
                print(f"OK*   {q}  (jawna odmowa: {got[0][1][:60]})")
                ok += 1
            else:
                print(f"FAIL  {q}  (oczekiwano jawnej odmowy, a jest wynik)")
                bad += 1
            continue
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
        if q in STRICT_ORDER:
            same = got_rows == exp_rows
        else:
            same = same_set(got_rows, exp_rows)
        if same:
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
