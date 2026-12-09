# WhatsApp: подключение (когда будет аккаунт Meta)

## Как это работает для пользователя
1. В форме отмечает «Также уведомлять в WhatsApp», выбирает код страны, вводит номер. Почта обязательна всегда.
2. После «Start tracking» алерт уже работает по почте. Появляется блок «Подтвердите WhatsApp»: кнопка/QR открывает WhatsApp с готовым сообщением `TF-XXXXXXXX`.
3. Пользователь отправляет его (бесплатно, входящее сообщение). Сервер сверяет номер отправителя с введённым (последние 8 цифр). Совпало → WhatsApp подключён, дальше уведомления по выбранной частоте.
4. В каждом сообщении ссылка «купить» → `/go/<токен>`: считаем переход, добавляем метку `marker.a<id>` и делаем обычный редирект 302 на Aviasales.

Подтверждение через входящее сообщение — самый дешёвый способ: Meta не берёт плату за входящие, а номер отправителя приходит в webhook подписанным (подделать нельзя). Платный вариант (код-OTP шаблоном Authentication) в коде не используется.

## Что сделать в Meta
1. business.facebook.com → создать Business portfolio → WhatsApp Business Account (WABA), добавить номер (не привязанный к обычному WhatsApp).
2. developers.facebook.com → App (тип Business) → добавить продукт WhatsApp.
3. System User с постоянным токеном (права `whatsapp_business_messaging`, `whatsapp_business_management`).
4. Webhook: URL `https://ticketfinder24.com/whatsapp/webhook`, Verify token = ваш `WHATSAPP_VERIFY_TOKEN`, подписка на поле `messages`.

## .env на сервере (значения вводить только на сервере, в чат не отправлять)
```
WHATSAPP_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_BUSINESS_ACCOUNT_ID=
WHATSAPP_BUSINESS_NUMBER=60XXXXXXXXX      # номер бизнеса цифрами
WHATSAPP_APP_SECRET=
WHATSAPP_VERIFY_TOKEN=любая-длинная-строка
```
Пока переменные пустые, блок WhatsApp в форме скрыт, сайт работает по почте.

## Команды после заполнения .env
```
docker compose -f docker-compose.prod.yml up -d --build
docker compose -f docker-compose.prod.yml exec api python -m app.whatsapp check
docker compose -f docker-compose.prod.yml exec api python -m app.whatsapp templates   # 10 шаблонов на согласование
```
Шаблоны проходят проверку Meta (обычно минуты–сутки). Пока их нет, уведомления работают только внутри 24-часового окна после сообщения пользователя.

## Покупки
- Бронирования приходят из статистики Travelpayouts (`app/bookings.py`, задача `sync_bookings` каждые 30 минут, использует `TRAVELPAYOUTS_TOKEN`). Задержка: от часов до дней.
- Таблица `bookings`: action_id, состояние (processing = забронировано, paid = подтверждено, cancelled), сумма, комиссия, `is_mobile_app`, метка алерта. Записи сохраняются и без привязки к алерту.
- Если метка алерта найдена, алерт получает `purchased_at`, статус `purchased`, уведомления прекращаются.
- Формат ответа Travelpayouts (названия полей) писался по документации; после первой реальной покупки проверьте `SELECT * FROM bookings;` и при необходимости поправьте `apply_row`.

## Приложение Aviasales против браузера
`/go` делает серверный редирект без промежуточной страницы с кнопкой (нажатие кнопки как раз и открывает приложение). Это снижает шанс открытия приложения, но гарантировать 100% нельзя: сам Aviasales может показать баннер «открыть в приложении». Покупки в приложении видны в статистике по `is_mobile_app` и часто без метки.
