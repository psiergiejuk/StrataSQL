#!/usr/bin/env python3
"""check_dml.py — odbiór etapu 5.4: DML z SQL-a, transakcje, trwałość wyniku.

Kryterium z docs/ZAPIS.md: stan bazy po serii operacji ma być **taki sam jak
w sqlite3** po tym samym ciągu. Dlatego każdy test uruchamia ten sam skrypt
dwa razy — raz naszym `build/sqlsh`, raz `sqlite3` — i porównuje wynik.

  1. bezpieczeństwo: build/bench.db nietknięty (sha256 przed/po), wszystko na
     kopiach w katalogu tymczasowym
  2. DML end-to-end: INSERT / UPDATE / DELETE -> integrity_check ok, stan
     identyczny z sqlite3, .dump równy
  2c. format REAL: ten sam tekst co sqlite3 (`%!.15g`), ten sam `.dump`,
      integrity — czyli wartości i wydruk zgodne wzorcowi
  2b. NULL w kolumnie indeksowanej: INSERT bez kolumny n, `SET n = NULL`,
     ujemne n, `WHERE n IS NULL` — wpis w indeksie powstaje także dla NULL
  3. transakcje: BEGIN..ROLLBACK wraca do stanu wyjściowego (bajt w bajt),
     BEGIN..COMMIT utrwala, błędy BEGIN/COMMIT/ROLLBACK bez transakcji
  4. regresja 5.4: UPDATE kolumny indeksowanej w 10 pasmach po 3000 wierszy —
     wcześniej kończyło się `bt.update_row = -4` i brakiem wpisu w indeksie;
     teraz: integrity_check ok i **każdy** wiersz ma wpis (n, rowid) w idx_n
  5. czas: INSERT 5000 / DELETE 5000 / UPDATE 1000 — nasz sqlsh vs sqlite3 CLI
     (best-of-3, taskset -c 0, warm cache)

Użycie:  python3 tools/check_dml.py [--db build/bench.db]
"""
import argparse
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SQLSH = os.path.join(ROOT, "build", "sqlsh")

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


def run_ours(db, script):
    p = subprocess.run([SQLSH, db, script], capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def run_sqlite(db, script):
    """Ten sam skrypt (jedno polecenie na linię) dla CLI sqlite3 — z ';'."""
    with open(script) as f:
        body = "".join(line.rstrip("\n") + ";\n" for line in f if line.strip())
    semi = script + ".semi"
    with open(semi, "w") as f:
        f.write(body)
    p = subprocess.run(["sqlite3", db], stdin=open(semi), capture_output=True, text=True)
    return p.returncode, p.stdout, p.stderr


def agg(path):
    con = sqlite3.connect(path)
    try:
        cnt, sv, sn = con.execute("SELECT count(*), sum(val), sum(n) FROM t").fetchone()
        ic = [r[0] for r in con.execute("PRAGMA integrity_check")]
        pages = con.execute("PRAGMA page_count").fetchone()[0]
        return dict(count=cnt, sum_val=sv, sum_n=sn, integrity=ic, pages=pages)
    finally:
        con.close()


def rows(path):
    con = sqlite3.connect(path)
    try:
        return list(con.execute("SELECT id, cat, val, n FROM t ORDER BY id"))
    finally:
        con.close()


def same_rows(a, b, tol=1e-9):
    if len(a) != len(b):
        return False, f"różna liczba wierszy: {len(a)} vs {len(b)}"
    for ra, rb in zip(a, b):
        if ra[0] != rb[0] or ra[1] != rb[1] or ra[3] != rb[3]:
            return False, f"różny wiersz: {ra} vs {rb}"
        va, vb = ra[2], rb[2]
        if (va is None) != (vb is None):
            return False, f"NULL vs wartość: {ra} vs {rb}"
        if va is not None:
            if abs(va - vb) > tol * max(1.0, abs(vb)):
                return False, f"różna wartość val: {va} vs {vb} (id={ra[0]})"
    return True, ""


def index_kompletny(path):
    """Ile wpisów ma indeks idx_n — policzone przez sqlite3 jako skan po indeksie.

    sqlite3 nie pozwala czytać indeksu po nazwie jak tabeli, ale `INDEXED BY`
    wymusza skan pokrywający po idx_n, więc count(*) liczy WPISY INDEKSU.
    Brak wpisu dla wiersza oznacza, że liczba wpisów < liczby wierszy tabeli
    (a `PRAGMA integrity_check` dodatkowo wskazuje konkretny wiersz).
    """
    con = sqlite3.connect(path)
    try:
        w_idx = con.execute("SELECT count(*) FROM t INDEXED BY idx_n").fetchone()[0]
        w_tab = con.execute("SELECT count(*) FROM t NOT INDEXED").fetchone()[0]
        return w_tab - w_idx
    finally:
        con.close()


def dump(path):
    p = subprocess.run(["sqlite3", path, ".dump"], capture_output=True, text=True)
    return p.stdout


def pisz(name, text):
    with open(name, "w") as f:
        f.write(text)


def best_ms(cmd, n=3):
    best = None
    for _ in range(n):
        t0 = time.perf_counter()
        p = subprocess.run(cmd, capture_output=True, text=True)
        dt = (time.perf_counter() - t0) * 1000.0
        if p.returncode != 0:
            return None
        best = dt if best is None else min(best, dt)
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(ROOT, "build", "bench.db"))
    args = ap.parse_args()

    if not os.path.exists(SQLSH):
        print(f"brak {SQLSH} — zrób `make build`", file=sys.stderr)
        return 2
    src = args.db
    if not os.path.exists(src):
        print(f"brak {src} — zrób `make db`", file=sys.stderr)
        return 2

    sha_before = sha(src)
    tmp = tempfile.mkdtemp(prefix="stratasql-dml-")
    try:
        base = os.path.join(tmp, "base.db")
        shutil.copy2(src, base)

        # ---------------- 1. bezpieczeństwo ----------------
        ok("build/bench.db istnieje i jest kopiowany, nie edytowany", True, src)

        # ---------------- 2. DML end-to-end ----------------
        dml = """INSERT INTO t (id, cat, val, n) VALUES (200001, 'catA', 1.5, 42)
INSERT INTO t (id, cat, val, n) VALUES (200002, 'catB', -2.25, 43)
INSERT INTO t VALUES (200004, NULL, NULL, 44)
UPDATE t SET val = val * 2 WHERE id = 200001
UPDATE t SET cat = 'zz', n = n + 100 WHERE n >= 43
DELETE FROM t WHERE id = 200002
DELETE FROM t WHERE n >= 999
SELECT count(*), sum(n) FROM t
"""
        sc = os.path.join(tmp, "dml.sql")
        pisz(sc, dml)
        ours, ref = os.path.join(tmp, "ours.db"), os.path.join(tmp, "ref.db")
        shutil.copy2(base, ours)
        shutil.copy2(base, ref)
        rc, out, err = run_ours(ours, sc)
        rc2, out2, err2 = run_sqlite(ref, sc)
        ok("DML: nasz sqlsh kończy się bez błędu", rc == 0, f"rc={rc} {err.strip()[:80]}")
        ok("DML: sqlite3 kończy się bez błędu", rc2 == 0, f"rc={rc2}")
        a, b = agg(ours), agg(ref)
        ok("DML: integrity_check = ok", a["integrity"] == ["ok"], str(a["integrity"][:2]))
        ok("DML: count zgodny z sqlite3", a["count"] == b["count"], f"{a['count']} vs {b['count']}")
        ok("DML: sum(n) zgodny", a["sum_n"] == b["sum_n"], f"{a['sum_n']} vs {b['sum_n']}")
        same, why = same_rows(rows(ours), rows(ref))
        ok("DML: wszystkie wiersze zgodne (val z tolerancją 1e-9)", same, why)
        du, dr = dump(ours), dump(ref)
        ok("DML: .dump bajt w bajt jak w sqlite3", du == dr,
           "" if du == dr else f"{len(du)} vs {len(dr)} bajtów")
        ok("DML: brak brakujących wpisów w idx_n", index_kompletny(ours) == 0,
           f"brakuje {index_kompletny(ours)} wpisów")

        # ---------------- 2b. NULL w kolumnie indeksowanej ----------------
        # sqlite3 zapisuje w indeksie wpis także dla NULL (serial type 0, sortuje
        # przed wszystkimi wartościami). Nasz sqlsh musi zrobić to samo, inaczej
        # .dump i integrity_check się rozjadą.
        nul = """INSERT INTO t (id) VALUES (210001)
INSERT INTO t (id, n) VALUES (210002, 5)
INSERT INTO t (id, cat, val, n) VALUES (210003, 'x', 1.5, NULL)
INSERT INTO t (id, n) VALUES (210004, -7)
INSERT INTO t (id, n) VALUES (210005, 0)
UPDATE t SET n = NULL WHERE id = 210002
UPDATE t SET n = 3 WHERE id = 210001
UPDATE t SET n = n + 1 WHERE n < 0
UPDATE t SET cat = 'zz' WHERE n IS NULL
SELECT count(*), sum(n) FROM t
"""
        sc_n = os.path.join(tmp, "null.sql")
        pisz(sc_n, nul)
        nul_o, nul_r = os.path.join(tmp, "null_o.db"), os.path.join(tmp, "null_r.db")
        shutil.copy2(base, nul_o)
        shutil.copy2(base, nul_r)
        rc, out, err = run_ours(nul_o, sc_n)
        rc2, out2, err2 = run_sqlite(nul_r, sc_n)
        ok("NULL: nasz sqlsh kończy się bez błędu", rc == 0, f"rc={rc} {err.strip()[:80]}")
        ok("NULL: sqlite3 kończy się bez błędu", rc2 == 0, f"rc={rc2}")
        an, bn = agg(nul_o), agg(nul_r)
        ok("NULL: integrity_check = ok", an["integrity"] == ["ok"], str(an["integrity"][:2]))
        ok("NULL: count i sum(n) zgodne z sqlite3",
           an["count"] == bn["count"] and an["sum_n"] == bn["sum_n"],
           f"{an['count']}/{an['sum_n']} vs {bn['count']}/{bn['sum_n']}")
        du, dr = dump(nul_o), dump(nul_r)
        ok("NULL: .dump bajt w bajt jak w sqlite3", du == dr,
           "" if du == dr else "różnica w wierszach z NULL")
        ok("NULL: wpis w indeksie dla każdego wiersza (także NULL)",
           index_kompletny(nul_o) == 0, f"brakuje {index_kompletny(nul_o)} wpisów")
        con = sqlite3.connect(nul_o)
        try:
            w_nul = con.execute(
                "SELECT count(*) FROM t INDEXED BY idx_n WHERE n IS NULL").fetchone()[0]
        finally:
            con.close()
        con = sqlite3.connect(nul_r)
        try:
            r_nul = con.execute(
                "SELECT count(*) FROM t INDEXED BY idx_n WHERE n IS NULL").fetchone()[0]
        finally:
            con.close()
        ok("NULL: NULL-e w indeksie policzone jak w sqlite3", w_nul == r_nul,
           f"{w_nul} vs {r_nul}")

        # porządkowanie w indeksie: pozycje skrajne muszą się zgadzać z sqlite3
        # (NULL ma sortować przed każdą wartością — inaczej integrity_check
        #  sqlite3 zgłosiłby "row missing from index")
        def skrajne(path):
            con = sqlite3.connect(path)
            try:
                pierwsze = [r[0] for r in con.execute(
                    "SELECT n FROM t INDEXED BY idx_n ORDER BY n LIMIT 3")]
                ostatnie = [r[0] for r in con.execute(
                    "SELECT n FROM t INDEXED BY idx_n ORDER BY n DESC LIMIT 3")]
            finally:
                con.close()
            return pierwsze, ostatnie

        p_o, o_o = skrajne(nul_o)
        p_r, o_r = skrajne(nul_r)
        ok("NULL: porządek w indeksie jak w sqlite3 (NULL pierwszy)",
           p_o == p_r and o_o == o_r, f"{p_o}..{o_o} vs {p_r}..{o_r}")

        # ---------------- 2c. format REAL jak w sqlite3 ----------------
        # sqlite3 CLI wypisuje REAL przez `%!.15g` — 15 cyfr znaczących, "3.0",
        # "1.0e-05". Nasz sqlsh ma dawać dokładnie ten sam tekst.
        real = """INSERT INTO t (id, cat, val, n) VALUES (220001, 'r1', 3.0, 1)
INSERT INTO t (id, cat, val, n) VALUES (220002, 'r2', 0.1, 2)
INSERT INTO t (id, cat, val, n) VALUES (220003, 'r3', 100.97812173478, 3)
INSERT INTO t (id, cat, val, n) VALUES (220004, 'r4', 0.00001, 4)
INSERT INTO t (id, cat, val, n) VALUES (220005, 'r5', -42.125, 5)
INSERT INTO t (id, cat, val, n) VALUES (220006, 'r6', 1234567.875, 6)
INSERT INTO t (id, cat, val, n) VALUES (220007, 'r7', 0.0001, 7)
INSERT INTO t (id, cat, val, n) VALUES (220008, 'r8', 2500.0, 8)
SELECT id, val FROM t WHERE id >= 220001 AND id <= 220008 ORDER BY id
"""
        sc_r = os.path.join(tmp, "real.sql")
        pisz(sc_r, real)
        r_o, r_r = os.path.join(tmp, "real_o.db"), os.path.join(tmp, "real_r.db")
        shutil.copy2(base, r_o)
        shutil.copy2(base, r_r)
        rc, out, err = run_ours(r_o, sc_r)
        rc2, out2, err2 = run_sqlite(r_r, sc_r)
        ok("REAL: nasz sqlsh kończy się bez błędu", rc == 0, f"rc={rc} {err.strip()[:60]}")
        nasze = [ln for ln in out.split("\n") if ln.startswith("2200")]
        obce = [ln for ln in out2.split("\n") if ln.startswith("2200")]
        ok("REAL: ten sam tekst co sqlite3 (15 cyfr, '3.0', '1.0e-05')",
           nasze == obce, f"{nasze[:2]} vs {obce[:2]}" if nasze != obce else f"{len(nasze)} wierszy")
        ok("REAL: .dump identyczny", dump(r_o) == dump(r_r),
           "" if dump(r_o) == dump(r_r) else "różnica w dumpie")
        ok("REAL: integrity_check = ok", agg(r_o)["integrity"] == ["ok"])

        # ---------------- 3. transakcje ----------------
        tx = """BEGIN
INSERT INTO t (id, cat, val, n) VALUES (300001, 'roll', 1.0, 7)
UPDATE t SET n = 12345 WHERE id = 1
ROLLBACK
"""
        sc_tx = os.path.join(tmp, "tx.sql")
        pisz(sc_tx, tx)
        t1 = os.path.join(tmp, "t1.db")
        shutil.copy2(base, t1)
        rc, out, err = run_ours(t1, sc_tx)
        ok("TX: BEGIN..ROLLBACK bez błędu", rc == 0, f"rc={rc} {err.strip()[:60]}")
        ok("TX: ROLLBACK przywraca plik bajt w bajt", sha(t1) == sha(base),
           f"{sha(t1)[:12]} vs {sha(base)[:12]}")
        tx2 = """BEGIN
INSERT INTO t (id, cat, val, n) VALUES (300002, 'commit', 2.0, 8)
COMMIT
"""
        sc_tx2 = os.path.join(tmp, "tx2.sql")
        pisz(sc_tx2, tx2)
        t2 = os.path.join(tmp, "t2.db")
        shutil.copy2(base, t2)
        rc, out, err = run_ours(t2, sc_tx2)
        c2 = agg(t2)
        ok("TX: BEGIN..COMMIT utrwala wiersz", rc == 0 and c2["count"] == agg(base)["count"] + 1,
           f"rc={rc} count={c2['count']}")
        ok("TX: integrity_check po COMMIT", c2["integrity"] == ["ok"], str(c2["integrity"][:2]))
        bad = """COMMIT
"""
        sc_bad = os.path.join(tmp, "bad.sql")
        pisz(sc_bad, bad)
        t3 = os.path.join(tmp, "t3.db")
        shutil.copy2(base, t3)
        rc, out, err = run_ours(t3, sc_bad)
        ok("TX: COMMIT bez BEGIN -> błąd", rc != 0, (err or out).strip()[:60])
        ok("TX: błąd COMMIT nie zmienia pliku", sha(t3) == sha(base))

        # ---------------- 4. regresja 5.4: UPDATE indeksowanej kolumny w pasmach ----
        bands = "".join(
            f"UPDATE t SET n = n + 100 WHERE n >= 44 AND id >= {170000 + i * 3000} "
            f"AND id < {170000 + (i + 1) * 3000}\n"
            for i in range(10))
        sc_bands = os.path.join(tmp, "bands.sql")
        pisz(sc_bands, bands)
        bb, br = os.path.join(tmp, "bands_ours.db"), os.path.join(tmp, "bands_ref.db")
        shutil.copy2(base, bb)
        shutil.copy2(base, br)
        rc, out, err = run_ours(bb, sc_bands)
        rc2, out2, err2 = run_sqlite(br, sc_bands)
        ok("PASMA: 10 transakcji po 3000 UPDATE bez błędu", rc == 0,
           f"rc={rc} {(err or out).strip()[:80]}")
        ab = agg(bb)
        ok("PASMA: integrity_check = ok (regresja -4)", ab["integrity"] == ["ok"],
           str(ab["integrity"][:3]))
        ok("PASMA: każdy wiersz ma wpis w idx_n", index_kompletny(bb) == 0,
           f"brakuje {index_kompletny(bb)}")
        same, why = same_rows(rows(bb), rows(br))
        ok("PASMA: stan identyczny z sqlite3", same, why)
        ok("PASMA: sum(n) zgodny", ab["sum_n"] == agg(br)["sum_n"],
           f"{ab['sum_n']} vs {agg(br)['sum_n']}")
        print(f"      (page_count: nasz {ab['pages']}, sqlite3 {agg(br)['pages']}"
              f" — scalanie stron to etap 5.5)")

        # ---------------- 5. czas: nasz sqlsh vs sqlite3 CLI ----------------
        def skrypt(nazwa, tresc):
            sc = os.path.join(tmp, nazwa + ".sql")
            pisz(sc, tresc)
            with open(sc) as f:
                pisz(sc + ".semi", "".join(l.rstrip("\n") + ";\n" for l in f if l.strip()))
            return sc

        def czas(cmd, stdin_path=None):
            t0 = time.perf_counter()
            with (open(stdin_path) if stdin_path else open(os.devnull)) as f:
                p = subprocess.run(cmd, stdin=(f if stdin_path else subprocess.DEVNULL),
                                   capture_output=True, text=True)
            dt = (time.perf_counter() - t0) * 1000.0
            return dt if p.returncode == 0 else None

        def pomiar(nazwa, tresc, przygotowanie):
            """przygotowanie(db) ustawia stan wyjściowy; mierzymy samo polecenie"""
            sc = skrypt(nazwa, tresc)
            tos, trs = [], []
            stan = []
            for _ in range(3):
                for plik in (ours_t, ref_t):
                    shutil.copy2(base, plik)
                    przygotowanie(plik)
                tos.append(czas(["taskset", "-c", "0", SQLSH, ours_t, sc]))
                trs.append(czas(["taskset", "-c", "0", "sqlite3", ref_t], sc + ".semi"))
                a, b = agg(ours_t), agg(ref_t)
                stan.append((a["count"], b["count"], a["integrity"] == ["ok"]))
            tos = [t for t in tos if t is not None]
            trs = [t for t in trs if t is not None]
            if tos and trs:
                to, tr = min(tos), min(trs)
                print(f"      czas {nazwa:12s}: nasz {to:7.1f} ms   sqlite3 {tr:7.1f} ms"
                      f"   ({to / tr:.2f}x)")
                ok(f"czas {nazwa}: nie więcej niż 20x sqlite3", to <= tr * 20,
                   f"{to:.0f} vs {tr:.0f} ms")
            else:
                ok(f"czas {nazwa}", False, "pomiar nieudany")
            ost = stan[-1] if stan else (0, 0, False)
            ok(f"{nazwa}: ten sam stan co sqlite3 i integrity ok",
               ost[0] == ost[1] and ost[2], f"count {ost[0]} vs {ost[1]}, integrity {ost[2]}")

        ours_t, ref_t = os.path.join(tmp, "time_o.db"), os.path.join(tmp, "time_r.db")

        ins = "".join(
            f"INSERT INTO t (id, cat, val, n) VALUES ({400000 + i}, 'tim', {i * 0.5}, {i % 1000})\n"
            for i in range(5000))

        def nic(plik):
            pass

        def wstaw5000(plik):
            # stan wyjściowy dla DELETE robimy naszym programem, żeby mierzyć tylko DELETE
            sc = skrypt("prep", ins)
            subprocess.run([SQLSH, plik, sc], capture_output=True, text=True)

        pomiar("INSERT 5000", ins, nic)
        pomiar("DELETE 5000", "DELETE FROM t WHERE id >= 400000\n", wstaw5000)
        pomiar("UPDATE 1000", "UPDATE t SET n = n + 1 WHERE id < 1000\n", nic)

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    ok("build/bench.db nietknięty (sha256)", sha(src) == sha_before)

    print()
    if fails:
        print(f"NIEPOWODZENIA ({len(fails)}): " + "; ".join(fails))
        return 1
    print("WSZYSTKO OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
