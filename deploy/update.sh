#!/usr/bin/env bash
# Обновление до последней версии из git: pull, зависимости по lock-файлу, перезапуск.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="$HOME/.local/bin:$PATH"

cd "$APP_DIR"
echo '==> git pull'
git pull --ff-only
echo '==> uv sync'
uv sync --frozen
echo '==> перезапуск'
systemctl --user restart inboxbot
sleep 5
systemctl --user is-active --quiet inboxbot && echo 'Бот работает' || {
    echo 'Сервис не поднялся: journalctl --user -u inboxbot -n 50' >&2
    exit 1
}
