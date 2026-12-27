#!/bin/sh
# Ustawia opis i tematy repozytorium GitHub (wymaga zalogowanego `gh`).
#   scripts/github-meta.sh [właściciel/repo]     domyślnie: psiergiejuk/StrataSQL
set -e
REPO="${1:-psiergiejuk/StrataSQL}"

gh repo edit "$REPO" \
    --description "Czytnik plików SQLite w STRATA: B-tree, varinty, rekordy, podzbiór SQL — 18/18 zapytań zgodnych z sqlite3" \
    --add-topic sqlite \
    --add-topic strata \
    --add-topic database \
    --add-topic btree \
    --add-topic query-engine \
    --add-topic benchmark \
    --add-topic read-only \
    --add-topic polish

echo "gotowe: https://github.com/$REPO"
