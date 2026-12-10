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
        "body": "✈️ *Price alert*\n\n🛫 Route: {{1}}\n💰 Price: {{2}} (all passengers)\n🎯 Your target: {{3}}\n📅 Dates: {{4}}\n\nPrices may change before you book.",
        "footer": "Reply STOP to unsubscribe",
        "view": "View details",
        "cta": "View ticket",
        "stop_one": "Stop this search",
        "stop_all": "Stop WhatsApp",
    },
    "ru": {
        "body": "✈️ *Оповещение о цене*\n\n🛫 Маршрут: {{1}}\n💰 Цена: {{2}} (за всех пассажиров)\n🎯 Ваша цель: {{3}}\n📅 Даты: {{4}}\n\nЦена может измениться до покупки.",
        "footer": "Ответьте СТОП, чтобы отписаться",
        "view": "Посмотреть детали",
        "cta": "Посмотреть билет",
        "stop_one": "Остановить поиск",
        "stop_all": "Отключить WhatsApp",
    },
    "es": {
        "body": "✈️ *Alerta de precio*\n\n🛫 Ruta: {{1}}\n💰 Precio: {{2}} (todos los pasajeros)\n🎯 Tu objetivo: {{3}}\n📅 Fechas: {{4}}\n\nLos precios pueden cambiar antes de que compres.",
        "footer": "Responde STOP para darte de baja",
        "view": "Ver detalles",
        "cta": "Ver billete",
        "stop_one": "Detener búsqueda",
        "stop_all": "Parar WhatsApp",
    },
    "de": {
        "body": "✈️ *Preisalarm*\n\n🛫 Strecke: {{1}}\n💰 Preis: {{2}} (alle Reisenden)\n🎯 Dein Wunschpreis: {{3}}\n📅 Daten: {{4}}\n\nDie Preise können sich vor der Buchung ändern.",
        "footer": "Antworte STOP zum Abbestellen",
        "view": "Details ansehen",
        "cta": "Ticket ansehen",
        "stop_one": "Suche beenden",
        "stop_all": "WhatsApp beenden",
    },
    "fr": {
        "body": "✈️ *Alerte de prix*\n\n🛫 Trajet : {{1}}\n💰 Prix : {{2}} (tous les passagers)\n🎯 Votre cible : {{3}}\n📅 Dates : {{4}}\n\nLes prix peuvent changer avant la réservation.",
        "footer": "Répondez STOP pour vous désabonner",
        "view": "Voir les détails",
        "cta": "Voir le billet",
        "stop_one": "Arrêter recherche",
        "stop_all": "Arrêter WhatsApp",
    },
    "pt": {
        "body": "✈️ *Alerta de preço*\n\n🛫 Rota: {{1}}\n💰 Preço: {{2}} (todos os passageiros)\n🎯 O seu objetivo: {{3}}\n📅 Datas: {{4}}\n\nOs preços podem mudar antes de reservar.",
        "footer": "Responda STOP para cancelar",
        "view": "Ver detalhes",
        "cta": "Ver bilhete",
        "stop_one": "Parar pesquisa",
        "stop_all": "Parar WhatsApp",
    },
    "tr": {
        "body": "✈️ *Fiyat uyarısı*\n\n🛫 Güzergâh: {{1}}\n💰 Fiyat: {{2}} (tüm yolcular)\n🎯 Hedefiniz: {{3}}\n📅 Tarihler: {{4}}\n\nFiyatlar rezervasyondan önce değişebilir.",
        "footer": "Çıkmak için STOP yazın",
        "view": "Ayrıntıları gör",
        "cta": "Bileti görüntüle",
        "stop_one": "Aramayı durdur",
        "stop_all": "WhatsApp'ı durdur",
    },
    "ar": {
        "body": "✈️ *تنبيه سعر*\n\n🛫 المسار: {{1}}\n💰 السعر: {{2}} (لجميع الركاب)\n🎯 هدفك: {{3}}\n📅 التواريخ: {{4}}\n\nقد تتغير الأسعار قبل الحجز.",
        "footer": "أرسل STOP لإلغاء الاشتراك",
        "view": "عرض التفاصيل",
        "cta": "عرض التذكرة",
        "stop_one": "إيقاف البحث",
        "stop_all": "إيقاف واتساب",
    },
    "zh": {
        "body": "✈️ *价格提醒*\n\n🛫 航线：{{1}}\n💰 价格：{{2}}（全部乘客合计）\n🎯 您的目标价：{{3}}\n📅 日期：{{4}}\n\n预订前价格可能变动。",
        "footer": "回复 STOP 即可退订",
        "view": "查看详情",
        "cta": "查看机票",
        "stop_one": "停止此搜索",
        "stop_all": "停止 WhatsApp",
    },
    "ms": {
        "body": "✈️ *Amaran harga*\n\n🛫 Laluan: {{1}}\n💰 Harga: {{2}} (semua penumpang)\n🎯 Sasaran anda: {{3}}\n📅 Tarikh: {{4}}\n\nHarga mungkin berubah sebelum anda menempah.",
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