# Тесты Ticket Finder

Положите папку `tests` в корень проекта (рядом с `app/`). Ни один файл приложения тесты не меняют.

## Запуск (Mac, из корня проекта)

```bash
source .venv/bin/activate
pip install -r tests/requirements-test.txt
docker compose up -d db                 # нужен только Postgres; Redis подменяется fakeredis
python -m pytest tests -q
```

Тесты используют отдельную базу `ticketfinder_test` (создаётся сама) и очищают её перед каждым тестом.
Рабочая база `ticketfinder` не трогается. Другая база: `TEST_DATABASE_URL=postgresql+psycopg://tf:tf@localhost:5432/xxx_test`.

Письма никуда не уходят (SMTP подменён), в Aviasales/Kiwi/Meta/Travelpayouts запросов нет.

## Полезные команды

```bash
python -m pytest tests -q -k change          # только сценарии «при каждом изменении»
python -m pytest tests/test_notify_scenarios.py -v   # как работает приложение по времени
python -m pytest tests --cov=app --cov-report=term-missing   # покрытие кода
```

## Настоящая почта (необязательно)

```bash
docker compose up -d mailpit
python -m pytest tests/test_e2e_mailpit.py -v
```
Письма видны на http://localhost:8025. Без Mailpit этот тест пропускается.

## Файлы

| Файл | Что проверяет |
|---|---|
| test_notify_scenarios.py | частота писем (change / 1h / 3h / 24h) по времени, диапазоны цен, сбои SMTP, блокировка |
| test_tasks.py | истечение, отписка, доставка по каналам, очистка старых данных, синхронизация бронирований |
| test_providers_checker.py | окно дат, Aviasales, Kiwi, Fake, выбор лучшей цены, пересадки, багаж |
| test_api.py | все адреса сайта: страницы, создание алерта, лимиты, WhatsApp, /go, отписка |
| test_mailer.py | письмо на 10 языках, заголовки отписки, партнёрский блок |
| test_verification.py | подтверждение почты кодом, каналы, миграция старых алертов |
| test_whatsapp.py | привязка номера, СТОП, кнопки, окно 24 ч, лимит, шаблоны Meta |
| test_bookings.py | разбор бронирований Travelpayouts, статус purchased |
| test_schemas_models.py | валидация формы, модели, миграции, Celery-расписание |
| test_i18n_static.py | полнота переводов, юр. тексты, sitemap, JSON-LD, файлы логотипов |
| test_e2e_mailpit.py | настоящая отправка в Mailpit |
