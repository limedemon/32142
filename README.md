# Бот + Mini App в MAX для базы отдыха (Python + Bothost)

Готовый стартовый проект: в одном Python-процессе работают веб-сервер **FastAPI** (отдаёт Mini App с каталогом и ценами) и бот **MAX** (`maxapi`, Long Polling).

## Структура
- `main.py` — точка входа (FastAPI + автозапуск бота в фоне).
- `bot.py` — логика MAX-бота (принимает `pay_<id>_<date>_<qty>` после нажатия «Оплатить» в Mini App).
- `catalog.py` — каталог домиков/беседок/бани и цены.
- `static/index.html` — интерфейс Mini App (каталог, выбор даты, переход в бота через `WebApp.openMaxLink`).
- `requirements.txt` — зависимости для Bothost.

## Запуск на Bothost
1. Залейте папку в репозиторий на GitHub.
2. В Bothost выберите:
   - **Локация:** Россия
   - **Язык:** Python
   - **Использовать домен:** ✅ Включить
   - **Главный файл:** `main.py`
   - **Dockerfile:** ⬜ Не включать
3. Добавьте переменные окружения:
   - `BOT_TOKEN` — токен бота из `dev.max.ru`
   - `BOT_USERNAME` — username бота в MAX (без `@`)
4. После деплоя откройте выданный `https://botXXXX.bothost.tech` **с телефона без VPN** — должен открыться каталог базы отдыха.
