"""Шаблон WhatsApp «price_alert» (категория UTILITY) на 10 языков.

Один источник правды: эти же тексты используются для отправки сообщений (внутри окна 24 ч как обычный текст,
вне окна как шаблон) и для создания шаблонов в Meta командой
    python -m app.whatsapp templates

Кнопка cta — текст кнопки-ссылки в обычном сообщении внутри окна 24 ч (≤ 20 символов); view — кнопка шаблона.
Переменные тела: {{1}} маршрут, {{2}} цена, {{3}} цель, {{4}} дата вылета (и возврата).
Ограничения Meta: тело ≤ 1024 символов, не начинается и не заканчивается переменной; подпись (footer) ≤ 60;
текст кнопок шаблона ≤ 25, кнопок-ответов в обычных сообщениях ≤ 20.
Текст намеренно сухой и без рекламы: иначе Meta переведёт шаблон в более дорогую категорию MARKETING.
"""

# наш код языка → код языка в WhatsApp
META_LANG = {"en": "en", "ru": "ru", "es": "es", "de": "de", "fr": "fr", "pt": "pt_PT", "tr": "tr", "ar": "ar", "zh": "zh_CN", "ms": "ms"}

# пример значений для согласования шаблона в Meta
EXAMPLE = ["KUL → IST", "$250", "$300", "Jan 10, 2027"]

TEMPLATES = {
    "en": {
        "body": "Price alert: {{1}} is now {{2}} for all passengers (your target: {{3}}). Departure: {{4}}. Prices may change before you book.",
        "footer": "Reply STOP to unsubscribe",
        "view": "View details",
        "cta": "View ticket",
        "stop_one": "Stop this search",
        "stop_all": "Stop WhatsApp",
    },
    "ru": {
        "body": "Оповещение о цене: {{1}} сейчас {{2}} за всех пассажиров (ваша цель: {{3}}). Вылет: {{4}}. Цена может измениться до покупки.",
        "footer": "Ответьте СТОП, чтобы отписаться",
        "view": "Посмотреть детали",
        "cta": "Посмотреть билет",
        "stop_one": "Остановить поиск",
        "stop_all": "Отключить WhatsApp",
    },
    "es": {
        "body": "Alerta de precio: {{1}} está ahora a {{2}} para todos los pasajeros (tu objetivo: {{3}}). Salida: {{4}}. Los precios pueden cambiar antes de que compres.",
        "footer": "Responde STOP para darte de baja",
        "view": "Ver detalles",
        "cta": "Ver billete",
        "stop_one": "Detener búsqueda",
        "stop_all": "Parar WhatsApp",
    },
    "de": {
        "body": "Preisalarm: {{1}} kostet jetzt {{2}} für alle Reisenden (dein Wunschpreis: {{3}}). Abflug: {{4}}. Die Preise können sich vor der Buchung ändern.",
        "footer": "Antworte STOP zum Abbestellen",
        "view": "Details ansehen",
        "cta": "Ticket ansehen",
        "stop_one": "Suche beenden",
        "stop_all": "WhatsApp beenden",
    },
    "fr": {
        "body": "Alerte de prix : {{1}} est maintenant à {{2}} pour tous les passagers (votre cible : {{3}}). Départ : {{4}}. Les prix peuvent changer avant la réservation.",
        "footer": "Répondez STOP pour vous désabonner",
        "view": "Voir les détails",
        "cta": "Voir le billet",
        "stop_one": "Arrêter recherche",
        "stop_all": "Arrêter WhatsApp",
    },
    "pt": {
        "body": "Alerta de preço: {{1}} está agora a {{2}} para todos os passageiros (o seu objetivo: {{3}}). Partida: {{4}}. Os preços podem mudar antes de reservar.",
        "footer": "Responda STOP para cancelar",
        "view": "Ver detalhes",
        "cta": "Ver bilhete",
        "stop_one": "Parar pesquisa",
        "stop_all": "Parar WhatsApp",
    },
    "tr": {
        "body": "Fiyat uyarısı: {{1}} şu anda tüm yolcular için {{2}} (hedefiniz: {{3}}). Kalkış: {{4}}. Fiyatlar rezervasyondan önce değişebilir.",
        "footer": "Çıkmak için STOP yazın",
        "view": "Ayrıntıları gör",
        "cta": "Bileti görüntüle",
        "stop_one": "Aramayı durdur",
        "stop_all": "WhatsApp'ı durdur",
    },
    "ar": {
        "body": "تنبيه سعر: {{1}} بسعر {{2}} الآن لجميع الركاب (هدفك: {{3}}). المغادرة: {{4}}. قد تتغير الأسعار قبل الحجز.",
        "footer": "أرسل STOP لإلغاء الاشتراك",
        "view": "عرض التفاصيل",
        "cta": "عرض التذكرة",
        "stop_one": "إيقاف البحث",
        "stop_all": "إيقاف واتساب",
    },
    "zh": {
        "body": "价格提醒：{{1}} 现价 {{2}}（全部乘客合计，您的目标价：{{3}}）。出发日期：{{4}}。预订前价格可能变动。",
        "footer": "回复 STOP 即可退订",
        "view": "查看详情",
        "cta": "查看机票",
        "stop_one": "停止此搜索",
        "stop_all": "停止 WhatsApp",
    },
    "ms": {
        "body": "Amaran harga: {{1}} kini {{2}} untuk semua penumpang (sasaran anda: {{3}}). Berlepas: {{4}}. Harga mungkin berubah sebelum anda menempah.",
        "footer": "Balas STOP untuk berhenti melanggan",
        "view": "Lihat butiran",
        "cta": "Lihat tiket",
        "stop_one": "Henti carian",
        "stop_all": "Henti WhatsApp",
    },
}


def fill(body: str, values: list[str]) -> str:
    """Подставить значения вместо {{1}}…{{4}} (для обычного сообщения внутри окна 24 ч)."""
    for i, v in enumerate(values, 1):
        body = body.replace("{{%d}}" % i, v)
    return body