# Ticket Finder: обновление (8 декабря 2026)

Распаковать в корень проекта поверх существующих файлов:  unzip -o ticket-finder-update.zip

Удалить (больше не используются, их заменил app/legal.py + static/legal/*.json):
  git rm app/static/privacy.html app/static/terms.html

Добавить в .gitignore:
  celerybeat-schedule*
  (если уже в git:  git rm --cached celerybeat-schedule celerybeat-schedule-shm celerybeat-schedule-wal)

Логотипы партнёров положить в app/static/partners/ : aviasales.svg, kiwi.svg, klook.svg, compensair.svg
(пока файла нет, карточка показывается без логотипа).

Переменные .env (необязательные):
  KIWI_API_KEY=        # пусто = Kiwi выключен
  KLOOK_URL= / COMPENSAIR_URL=   # пусто = блок не показывается в письмах

## Обновление 2: страница /flight-price-alerts
  app/static/flight-price-alerts.html  — новый дизайн + SEO-разметка
  app/static/sitemap.xml               — добавлены lastmod и priority
После заливки отправьте sitemap в Google Search Console и Bing Webmaster Tools и запросите индексацию страницы.

## Обновление 3: SEO главной страницы (app/static/index.html)
  canonical, robots, Open Graph, Twitter Card, theme-color, apple-touch-icon, JSON-LD (Organization, WebSite, WebApplication, WebPage)

## Обновление 4 (9 декабря 2026): WhatsApp, переходы и покупки
Новые: app/whatsapp.py, app/whatsapp_templates.py, app/bookings.py, WHATSAPP_SETUP.md
Изменены: app/main.py, models.py, schemas.py, migrate.py, config.py, tasks.py, mailer.py, celery_app.py, static/index.html, static/i18n/*.json, static/legal/*.json, requirements.txt (segno)
Новые таблицы создаются автоматически: link_clicks, bookings; новые поля alerts: whatsapp_phone, purchased_at.

## Обновление 5 (10 декабря 2026): подтверждение почты кодом, выбор каналов, безопасность
Новые: app/verify.py, tests/test_verification.py
Изменены: app/main.py, models.py, schemas.py, migrate.py, config.py, tasks.py, mailer.py, whatsapp.py,
  static/index.html, static/i18n/*.json, static/legal/*.json, Caddyfile, Dockerfile, docker-compose.yml, tests/*

Как работает:
  * В форме можно выбрать почту, WhatsApp или оба (выбор каналов виден, только если WhatsApp включён на сервере).
  * Алерт создаётся в статусе pending и ничего не ищет, пока не подтверждён хотя бы один канал:
    почта — 6-значным кодом из письма (поле ввода появляется под кнопкой «Начать поиск»),
    WhatsApp — сообщением с кодом привязки, как раньше.
  * Письма о ценах уходят только на подтверждённый адрес, WhatsApp — только на подтверждённый номер.
  * Неподтверждённые алерты удаляются через 48 часов (cleanup_old_data).
  * Отписка «от всех писем» снимается только после ввода кода из этого ящика (раньше любой мог снова подписать чужой адрес).
  * Код: 15 минут, 5 попыток, повторная отправка не чаще раза в минуту и не больше 5 раз, не больше 5 писем с кодом на адрес в час.
  * Галочка «Подтверждаю, что email указан верно» убрана: адрес подтверждается кодом.

Миграция автоматическая при старте api/worker. Все существующие алерты с почтой считаются подтверждёнными
  и продолжают работать без кода.

Новые переменные .env (необязательные, значения по умолчанию):
  EMAIL_CODE_TTL_MINUTES=15  EMAIL_CODE_MAX_ATTEMPTS=5  EMAIL_CODE_RESEND_SECONDS=60
  EMAIL_CODE_MAX_SENDS=5     EMAIL_CODES_PER_HOUR=5     PENDING_TTL_HOURS=48

Безопасность:
  * Caddyfile: заголовки HSTS, nosniff, X-Frame-Options, Referrer-Policy, Permissions-Policy; лимит тела запроса 1 МБ.
  * Dockerfile: приложение работает от пользователя app, не root.
  * docker-compose.yml (локальный): порты Postgres/Redis/Mailpit только на 127.0.0.1.

## Обновление 6 (10 декабря 2026): код подтверждения только один раз
Изменены: app/main.py, app/static/index.html, tests/test_api.py
  * Если адрес уже подтверждён кодом в другом трекинге и не отписан от всех писем, новый трекинг
    становится активным сразу, без кода. «Остановить этот поиск» подтверждение не сбрасывает,
    «Отписаться от всех писем» — сбрасывает (следующий трекинг снова попросит код).
  * Лимит EMAIL_CODES_PER_HOUR считает только реально отправленные коды.
  * Сайт загружает переводы с cache: "no-cache", чтобы после обновления не показывались ключи вместо текста.
