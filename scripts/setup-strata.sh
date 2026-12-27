#!/bin/sh
# Klonuje STRATA w wersji 9f9e280 (0.9.100) i aplikuje patche z patches/.
# W 9f9e280 upstream ma juz fsync/fdatasync/msync/pread64 w std/sys.core, zostaje
# tylko poprawka tablic [N]f64 (strata-f64-array-fix).
# Uzycie: scripts/setup-strata.sh [katalog_docelowy]   (domyslnie ../Strata)
set -e
DEST="${1:-../Strata}"
# ścieżki liczymy PRZED `cd`, inaczej względne wyjdą w katalogu STRATA
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/.." && pwd)"
REF="${STRATA_REF:-9f9e28043b2a48b70807d1cde0cad12d071dc16c}"
if [ ! -d "$DEST/.git" ]; then
    git clone https://github.com/psiergiejuk/Strata.git "$DEST"
fi
cd "$DEST"
git fetch --tags origin
git checkout "$REF"
PATCHDIR="$ROOT/patches"
for PATCH in "$PATCHDIR"/*.patch; do
    [ -e "$PATCH" ] || continue
    if git apply --check "$PATCH" 2>/dev/null; then
        git apply "$PATCH"
        echo "patch nalozony: $(basename "$PATCH")"
    else
        echo "patch nie pasuje (moze juz nalozony albo inne drzewo) — pomijam: $(basename "$PATCH")"
    fi
done
make bootstrap
echo "gotowe: $DEST/build/strata"
