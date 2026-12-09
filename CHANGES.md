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
