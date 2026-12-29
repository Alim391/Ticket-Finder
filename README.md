# Ticket Finder

A web service that watches flight prices. You choose a route, dates and the price you are ready to pay, and it emails you a booking link when a ticket drops to that price.

**Live:** [ticketfinder24.com](https://ticketfinder24.com)

<p>
  <img src="app/static/social/tf24-08-mobile-hero.jpg" width="260" alt="Home page">
  <img src="app/static/social/tf24-06-popular-cities.jpg" width="260" alt="Choosing a city">
  <img src="app/static/social/tf24-07-email-code.jpg" width="260" alt="Confirming the email with a code">
</p>

## What it does

- Checks active alerts every 5 minutes and keeps a price history
- Sends an email on every price change, or once in 1, 3 or 24 hours
- Starts a search only after the email is confirmed with a 6-digit code, so nobody can subscribe someone else's address
- Filters by date range, stops, baggage, class and number of passengers
- Interface and emails in 10 languages, including right-to-left Arabic
- Optional WhatsApp notifications (Meta Cloud API), off until the keys are set

## Stack

Python, FastAPI, SQLAlchemy, PostgreSQL, Celery, Redis, Docker Compose, Caddy, pytest.

## How it works

```mermaid
flowchart LR
    U[Browser] --> C[Caddy] --> A[FastAPI]
    A --> P[(PostgreSQL)]
    B[Celery beat] --> R[(Redis)] --> W[Celery worker]
    W --> P
    W --> F[Aviasales / Kiwi]
    W --> E[Email / WhatsApp]
```

Some decisions behind it:

- **No duplicate emails.** The worker claims the right to send with one atomic `UPDATE`, and a Redis lock allows only one check at a time. If sending fails, the state is rolled back and the next check tries again.
- **One provider can fail.** Each price source sits behind a common interface, and an error in one does not stop the others.
- **Protection from abuse.** Limits per IP and per email, and codes that expire and allow a few attempts only.
- **Data is not kept forever.** Finished alerts are deleted after 30 days, unconfirmed ones after 48 hours.

## Run locally

You need Python 3.14 and Docker.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d
echo "DEBUG=true" > .env
uvicorn app.main:app --reload
```

In two more terminals:

```bash
celery -A app.celery_app worker --loglevel=info
celery -A app.celery_app beat --loglevel=info
```

The site opens at http://localhost:8000 and the emails arrive at http://localhost:8025. With `DEBUG=true` and no API keys, a fake provider returns test prices.

All settings are in `app/config.py` and can be changed through `.env`. Real prices need `TRAVELPAYOUTS_TOKEN` and `TRAVELPAYOUTS_MARKER`.

## Tests

```bash
pip install -r tests/requirements-test.txt
docker compose up -d db
python -m pytest tests -q
```

About 370 tests. They use a separate database and send no real emails or API requests. Details are in [tests/README.md](tests/README.md).
