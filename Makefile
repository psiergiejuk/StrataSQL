# StrataSQL — czytnik/analityka plików SQLite napisany w STRATA.
#
#   make db      — wygeneruj bazę testową (200k wierszy, seed 42)
#   make build   — zbuduj programy (q, qt) i odpowiednik w C na SQLite
#   make check   — porównaj wyniki z sqlite3 (11 zapytań)
#   make bench   — pomiar czasu: StrataSQL vs SQLite
#   make repro   — uruchom reproduktory błędów kompilatora (patrz docs/BUGS-STRATA.md)
#   make check-index — kursor indeksu: skan w przód vs wstecz
#   make check-sys   — warstwa systemowa zapisu (wymaga patcha std: fsync/msync)
#
# Ścieżkę do kompilatora można nadpisać:  make STRATA=/sciezka/build/strata

STRATA ?= ../Strata/build/strata
DB       ?= build/bench.db
BENCH_DB ?= /tmp/stratasql-bench.db
CC     ?= gcc
CFLAGS ?= -O2
SRC    := core/db.core core/sql.core

.PHONY: all db build check check-index check-sys bench repro clean

all: build

build: build/q build/qt build/ref_all build/idx_scan_check build/syscall_check build/pgtest build/wr_check build/ins_check build/dml_check

$(DB):
	@mkdir -p $(dir $(DB))
	python3 tools/gen.py --out $(DB)

db: $(DB)

build/q: core/q.core $(SRC)
	@mkdir -p build
	$(STRATA) build core/q.core -o build/q

build/qt: core/qt.core $(SRC)
	@mkdir -p build
	$(STRATA) build core/qt.core -o build/qt

build/idx_scan_check: core/idx_scan_check.core $(SRC)
	@mkdir -p build
	$(STRATA) build core/idx_scan_check.core -o build/idx_scan_check

build/syscall_check: core/syscall_check.core
	@mkdir -p build
	$(STRATA) build core/syscall_check.core -o build/syscall_check

build/t1: core/t1.core $(SRC)
	@mkdir -p build
	$(STRATA) build core/t1.core -o build/t1

build/ref_all: benchmarks/ref_all.c
	@mkdir -p build
	$(CC) $(CFLAGS) $< -o $@ -lsqlite3 -lm

check: build/q $(DB)
	python3 tools/check.py --bin build/q --db $(DB)

# Pomiary robimy na tmpfs: katalog roboczy bywa na FUSE (~1 ms na odczyt),
# co karze SQLite (read()) bardziej niż StrataSQL (mmap) i zaciemnia wynik.
bench: build/qt build/ref_all $(DB)
	@cp $(DB) $(BENCH_DB)
	@echo "--- StrataSQL ---"
	taskset -c 0 ./build/qt $(BENCH_DB)
	@echo "--- SQLite 3 ---"
	taskset -c 0 ./build/ref_all $(BENCH_DB)

# reproduktory błędów STRATA (wymagają skompilowanego patcha, patrz README)
repro: $(STRATA)
	$(STRATA) run core/repro_f64_array.core
	$(STRATA) run core/repro_f64_acc.core
	$(STRATA) run core/index_cursor_check.core

# kontrola warstwy systemowej zapisu (pread64/fsync/fdatasync/msync + mmap RW)
# etap 5.0: enkoder strony — przepisanie kazdej strony w formie kanonicznej
build/pgtest: core/pgtest.core $(STRATA)
	@mkdir -p build
	$(STRATA) build core/pgtest.core -o $@

check-page: build/pgtest
	python3 tools/check_page.py

# etap 5.1: dziennik, atomowy commit, odtwarzanie po awarii
build/wr_check: core/wr_check.core core/wr.core $(STRATA)
	@mkdir -p build
	$(STRATA) build core/wr_check.core -o $@

check-tx: build/wr_check
	python3 tools/check_tx.py

# etap 5.2: INSERT z podzialami stron i utrzymaniem indeksu
build/ins_check: core/ins_check.core core/bt.core core/wr.core $(STRATA)
	@mkdir -p build
	$(STRATA) build core/ins_check.core -o $@

check-ins: build/ins_check build/q
	python3 tools/check_ins.py

# etap 5.3: DELETE, UPDATE, freelist
build/dml_check: core/dml_check.core core/bt.core core/wr.core $(STRATA)
	@mkdir -p build
	$(STRATA) build core/dml_check.core -o $@

check-del: build/dml_check build/ins_check build/q
	python3 tools/check_del.py

check-sys: build/syscall_check
	taskset -c 0 ./build/syscall_check

# kontrola kursora indeksu (przód vs tył) na wygenerowanej bazie
check-index: build/idx_scan_check $(DB)
	@cp $(DB) $(BENCH_DB)
	taskset -c 0 ./build/idx_scan_check $(BENCH_DB)

clean:
	rm -rf build
