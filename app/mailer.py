import smtplib
from email.message import EmailMessage

from app.config import settings
from app.models import Alert
from app.providers.base import Offer


def send_alert_email(alert: Alert, offer: Offer) -> None:
    unsubscribe_url = f"{settings.base_url}/unsubscribe/{alert.unsubscribe_token}"
    route = f"{alert.origin} → {alert.destination}"
    stops = "без пересадок" if offer.stops == 0 else f"пересадок: {offer.stops}"

    text = (
        f"Нашёлся билет {route} на {alert.depart_date}\n"
        f"Цена: ${offer.price_usd:.2f} (ваша цель: ${float(alert.target_price_usd):.2f}), {stops}\n\n"
        f"Купить: {offer.deeplink}\n\n"
        f"Остановить поиск по этому направлению: {unsubscribe_url}\n"
    )
    html = f"""
    <h2>Нашёлся билет {route}</h2>
    <p>Дата вылета: <b>{alert.depart_date}</b>, {stops}</p>
    <p>Цена: <b>${offer.price_usd:.2f}</b> (ваша цель: ${float(alert.target_price_usd):.2f})</p>
    <p><a href="{offer.deeplink}" style="background:#2563eb;color:#fff;padding:12px 20px;
       border-radius:8px;text-decoration:none;">Купить билет</a></p>
    <p style="color:#666;font-size:13px">Цена найдена в поисках Aviasales за последние 48 часов и могла измениться. Проверьте её на странице покупки.</p>
    <p><a href="{unsubscribe_url}">Остановить поиск по этому направлению</a></p>
    """

    msg = EmailMessage()
    msg["Subject"] = f"Билет {route} за ${offer.price_usd:.0f}"
    msg["From"] = settings.mail_from
    msg["To"] = alert.email
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=30) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password)
        smtp.send_message(msg)