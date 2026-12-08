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
