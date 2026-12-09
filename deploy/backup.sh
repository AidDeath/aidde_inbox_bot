#!/usr/bin/env bash
# Горячая копия SQLite + файлы не нужны (захват идёт через file_id Telegram).
# Использование: deploy/backup.sh [каталог_назначения]
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DEST="${1:-$ROOT/data/backups}"
mkdir -p "$DEST"
STAMP="$(date +%Y%m%d-%H%M%S)"

sqlite3 "$ROOT/data/inbox.db" ".backup '$DEST/inbox-$STAMP.db'"
gzip "$DEST/inbox-$STAMP.db"
# Хранить последние 30 копий
ls -1t "$DEST"/inbox-*.db.gz | tail -n +31 | xargs -r rm --
echo "$DEST/inbox-$STAMP.db.gz"
