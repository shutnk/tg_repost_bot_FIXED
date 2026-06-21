#!/bin/bash
# Telegram Repost Bot — Установка v2.1
# Исправления:
#   BUG4 FIX: путь определяется автоматически из расположения скрипта
#   BUG5 FIX: явно используется python3
#   BUG8 FIX: авторизация без timeout, пользователь завершает сам

set -e

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
BLUE='\033[0;34m'
NC='\033[0m'

echo -e "${BLUE}=======================================${NC}"
echo -e "${BLUE}   Telegram Repost Bot — Установка    ${NC}"
echo -e "${BLUE}=======================================${NC}"

# BUG4 FIX: определяем путь к проекту по расположению скрипта, не хардкодим ~/tg_repost_bot
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$SCRIPT_DIR"
echo -e "${BLUE}Папка проекта: ${PROJECT_DIR}${NC}"

echo -e "${YELLOW}[1/5] Обновление системы...${NC}"
apt-get update -y
apt-get install -y python3 python3-pip python3-venv python3-dev gcc libssl-dev

echo -e "${YELLOW}[2/5] Виртуальное окружение и зависимости...${NC}"
cd "$PROJECT_DIR"
python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip
# Сначала пробуем с cryptg (быстрое шифрование), если не собирается — ок, есть pycryptodome
pip install -r requirements.txt || pip install telethon python-dotenv pycryptodome
echo -e "${GREEN}Зависимости установлены.${NC}"

echo -e "${YELLOW}[3/5] Настройка автозапуска systemd...${NC}"
CURRENT_USER=$(whoami)

cat > /etc/systemd/system/tg_repost_bot.service << UNIT
[Unit]
Description=Telegram Repost Bot
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${CURRENT_USER}
WorkingDirectory=${PROJECT_DIR}
ExecStart=${PROJECT_DIR}/venv/bin/python3 bot.py
Restart=always
RestartSec=30
StandardOutput=journal
StandardError=journal
# Логи журнала не переполняются
SyslogIdentifier=tg_repost_bot

[Install]
WantedBy=multi-user.target
UNIT

systemctl daemon-reload
systemctl enable tg_repost_bot
echo -e "${GREEN}Автозапуск настроен.${NC}"

echo -e "${YELLOW}[4/5] Первый запуск — авторизация в Telegram...${NC}"
echo ""
echo -e "${BLUE}Бот попросит ввести:${NC}"
echo "  1. Номер телефона (пример: +77001234567)"
echo "  2. Код из Telegram"
echo "  3. Пароль 2FA (если включён)"
echo ""
echo -e "${YELLOW}После появления надписи 'Авторизация успешна.' нажмите Ctrl+C${NC}"
echo ""
read -p "Нажмите Enter для начала авторизации..."

source venv/bin/activate
# BUG8 FIX: без timeout — пользователь сам завершает Ctrl+C после авторизации
# timeout 120 убивал процесс до того как session файл сохранялся
python3 bot.py || true

echo ""
echo -e "${GREEN}Файл сессии создан. Запускаем службу...${NC}"

echo -e "${YELLOW}[5/5] Запуск службы...${NC}"
systemctl start tg_repost_bot
sleep 3

if systemctl is-active --quiet tg_repost_bot; then
    echo -e "${GREEN}=======================================${NC}"
    echo -e "${GREEN}      БОТ УСПЕШНО ЗАПУЩЕН! ✅          ${NC}"
    echo -e "${GREEN}=======================================${NC}"
    echo "  systemctl status tg_repost_bot    — статус"
    echo "  systemctl restart tg_repost_bot   — перезапуск"
    echo "  systemctl stop tg_repost_bot      — остановка"
    echo "  tail -f ${PROJECT_DIR}/bot.log    — логи файла"
    echo "  journalctl -u tg_repost_bot -f    — логи systemd"
else
    echo -e "${RED}Бот не запустился. Проверьте логи:${NC}"
    echo "  journalctl -u tg_repost_bot -n 50"
fi
