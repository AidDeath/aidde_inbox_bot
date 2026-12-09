#!/usr/bin/env bash
# Первичная установка inboxbot на сервере (Debian 13). Запускать от обычного пользователя, не root.
# Идемпотентен: повторный запуск обновит зависимости, юнит и перезапустит сервис.
set -euo pipefail

APP_DIR="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_DIR="$HOME/.config/systemd/user"
export PATH="$HOME/.local/bin:$PATH"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31mxx\033[0m %s\n' "$*" >&2; exit 1; }

[[ "$(id -u)" -ne 0 ]] || die 'Не запускай от root: сервис пользовательский.'

if [[ -r /etc/os-release ]]; then
    # shellcheck disable=SC1091
    . /etc/os-release
    if [[ "${ID:-}" != debian || "${VERSION_ID:-}" != 13 ]]; then
        warn "Ожидалась Debian 13, найдено: ${PRETTY_NAME:-неизвестно}. Продолжаю."
    fi
fi

# 1. Системные пакеты (нужен sudo, без него пропускаем с подсказкой)
if ! command -v git >/dev/null || ! command -v sqlite3 >/dev/null || ! command -v curl >/dev/null; then
    if sudo -v 2>/dev/null; then
        log 'Ставлю системные пакеты: git, sqlite3, curl'
        sudo apt-get update -qq
        sudo apt-get install -y -qq git sqlite3 curl ca-certificates
    else
        warn 'Нет sudo. Установи вручную: git, sqlite3, curl — и запусти скрипт снова.'
    fi
fi

# 1b. OCR для скриншотов (необязательно: без tesseract бот работает, просто не распознаёт текст)
if ! command -v tesseract >/dev/null && sudo -n true 2>/dev/null; then
    log 'Ставлю tesseract для OCR скриншотов (rus + eng)'
    sudo apt-get install -y -qq tesseract-ocr tesseract-ocr-rus tesseract-ocr-eng || warn 'tesseract не установлен, OCR отключён'
fi

# 2. uv (менеджер Python и зависимостей), в ~/.local/bin
if ! command -v uv >/dev/null; then
    command -v curl >/dev/null || die 'curl не найден'
    log 'Ставлю uv'
    curl -LsSf https://astral.sh/uv/install.sh | sh
fi
command -v uv >/dev/null || die 'uv не найден после установки'
UV_BIN="$(command -v uv)"

# 3. Зависимости строго по lock-файлу (Python 3.13 uv скачает сам при необходимости)
log 'Устанавливаю зависимости (uv sync)'
(cd "$APP_DIR" && uv sync --frozen)

# 3b. Модель распознавания голоса (base, ~150 МБ), чтобы первое голосовое не ждало загрузки
log 'Загружаю модель распознавания голоса (whisper base)'
(cd "$APP_DIR" && uv run python -c "from faster_whisper import download_model; download_model('base', output_dir='data/models')") \
    || warn 'Модель не загружена, загрузится при первом голосовом сообщении'

# 4. .env: создаём интерактивно, если его нет
if [[ ! -f "$APP_DIR/.env" ]]; then
    log 'Создаю .env'
    read -rp 'BOT_TOKEN (от @BotFather): ' token
    [[ -n "$token" ]] || die 'BOT_TOKEN пустой'
    read -rp 'OWNER_ID (Enter = 0, потом узнаешь через /start): ' owner
    owner="${owner:-0}"
    read -rp 'TIMEZONE [Europe/Moscow]: ' tz
    tz="${tz:-Europe/Moscow}"
    umask 077
    cat > "$APP_DIR/.env" <<EOF
BOT_TOKEN=$token
OWNER_ID=$owner
DATA_DIR=data
DIGEST_HOUR=9
TIMEZONE=$tz
LOG_LEVEL=INFO
EOF
    chmod 600 "$APP_DIR/.env"
else
    log '.env уже есть, не трогаю'
    chmod 600 "$APP_DIR/.env"
fi

# 5. Юнит systemd (пользовательский), пути подставляем под текущий каталог
log 'Регистрирую юнит inboxbot'
mkdir -p "$UNIT_DIR"
sed -e "s|__APP_DIR__|$APP_DIR|g" -e "s|__UV__|$UV_BIN|g" \
    "$APP_DIR/deploy/inboxbot.service" > "$UNIT_DIR/inboxbot.service"
systemctl --user daemon-reload
systemctl --user enable inboxbot >/dev/null
systemctl --user restart inboxbot

# 6. Автозапуск без входа в сессию (linger)
linger_on() { [[ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" == yes ]]; }
if linger_on; then
    log 'Linger включён: сервис переживёт перезагрузку без входа в систему'
elif loginctl enable-linger "$USER" 2>/dev/null && linger_on; then
    log 'Linger включён'
else
    warn "Linger не включён. Выполни от root или через sudo: sudo loginctl enable-linger $USER"
fi

sleep 5
if systemctl --user is-active --quiet inboxbot; then
    log 'Бот запущен'
    journalctl --user -u inboxbot --no-pager -n 3 || true
else
    die "Сервис не запустился. Смотри: journalctl --user -u inboxbot -n 50"
fi

log 'Готово. Если OWNER_ID=0 — напиши боту /start, впиши свой ID в .env и выполни: systemctl --user restart inboxbot'
