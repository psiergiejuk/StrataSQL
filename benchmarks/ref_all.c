// Pomiar odniesienia: te same zapytania przez C API SQLite (prepare raz, reset, best-of-5).
// Budowanie:  gcc -O2 ref_all.c -o ref_all -lsqlite3 -lm
// Uruchomienie: taskset -c 0 ./ref_all /sciezka/do/bench.db
#include <stdio.h>
#include <time.h>
#include <sqlite3.h>

#define NQ 13

static const char *Q[NQ] = {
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
};

static const char *L[NQ] = {
 "Q1  SELECT * LIMIT 3",
 "Q2  WHERE+ORDER rowid+LIMIT 5",
 "Q3  count/sum/sum",
 "Q4  WHERE text LIMIT 4",
 "Q5  ORDER BY n DESC",
 "Q6  min/max/avg",
 "Q7  WHERE id >=",
 "Q8  ORDER BY val DESC LIMIT 3",
 "Q9  GROUP BY cat (filtrowane)",
 "Q10 GROUP BY cat (pelna tabela)",
 "Q11 ORDER BY cat (tekst)",
 "Q12 ORDER BY cat DESC (tekst)",
 "Q13 ORDER BY val ASC LIMIT 3",
};

int main(int argc, char **argv) {
  const char *db = (argc > 1) ? argv[1] : "build/bench.db";
  sqlite3 *d;
  if (sqlite3_open_v2(db, &d, SQLITE_OPEN_READONLY, 0) != SQLITE_OK) {
    fprintf(stderr, "nie moge otworzyc %s\n", db);
    return 1;
  }
  sqlite3_stmt *st[NQ];
  for (int i = 0; i < NQ; i++) {
    if (sqlite3_prepare_v2(d, Q[i], -1, &st[i], 0) != SQLITE_OK) {
      fprintf(stderr, "prepare %d: %s\n", i, sqlite3_errmsg(d));
      return 1;
    }
  }
  for (int i = 0; i < NQ; i++) {
    long best = 1L << 40;
    for (int r = 0; r < 5; r++) {
      struct timespec a, b;
      clock_gettime(CLOCK_MONOTONIC, &a);
      sqlite3_reset(st[i]);
      while (sqlite3_step(st[i]) == SQLITE_ROW) {
        for (int c = 0; c < sqlite3_column_count(st[i]); c++) (void)sqlite3_column_type(st[i], c);
      }
      clock_gettime(CLOCK_MONOTONIC, &b);
      long us = (b.tv_sec - a.tv_sec) * 1000000L + (b.tv_nsec - a.tv_nsec) / 1000L;
      if (us < best) best = us;
    }
    printf("%s|%ld\n", L[i], best);
  }
  sqlite3_close(d);
  return 0;
}
