"""Страницы «Условия использования» и «Политика конфиденциальности» на 10 языках.

Тексты лежат в static/legal/<lang>.json. Язык выбирается так: ?lang=xx → заголовок Accept-Language → английский.
Формат раздела: [заголовок, блок, блок, ...]; блок-строка = абзац (<p>), блок-список = <ul>. HTML внутри строк
(<strong>, <a>) доверенный: файлы лежат в репозитории, пользовательского ввода тут нет.
"""
import json
from functools import lru_cache
from html import escape
from pathlib import Path

from app.config import settings
from app.i18n import DEFAULT_LANG, LANGS, RTL_LANGS

LEGAL_DIR = Path(__file__).parent / "static" / "legal"
DOCS = ("privacy", "terms")
LANG_NAMES = {
    "en": "English", "ru": "Русский", "es": "Español", "de": "Deutsch", "fr": "Français",
    "pt": "Português", "tr": "Türkçe", "ar": "العربية", "zh": "中文", "ms": "Bahasa Melayu",
}


@lru_cache(maxsize=None)
def _load(lang: str) -> dict:
    path = LEGAL_DIR / f"{lang}.json"
    if not path.exists():
        path = LEGAL_DIR / f"{DEFAULT_LANG}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def pick_lang(query_lang: str | None, accept_language: str | None) -> str:
    if query_lang and query_lang.lower() in LANGS:
        return query_lang.lower()
    ranked: list[tuple[float, str]] = []
    for part in (accept_language or "").split(","):
        tag, _, q = part.strip().partition(";q=")
        try:
            weight = float(q) if q else 1.0
        except ValueError:
            weight = 0.0
        ranked.append((weight, tag[:2].lower()))
    for _w, code in sorted(ranked, key=lambda x: -x[0]):
        if code in LANGS:
            return code
    return DEFAULT_LANG


def _blocks(items: list) -> str:
    out = []
    for block in items:
        if isinstance(block, list):
            out.append("<ul>" + "".join(f"<li>{li}</li>" for li in block) + "</ul>")
        else:
            out.append(f"<p>{block}</p>")
    return "".join(out)


def render(doc: str, lang: str) -> str:
    data = _load(lang)
    page = data[doc]
    meta = data["meta"]
    other = "terms" if doc == "privacy" else "privacy"
    direction = "rtl" if lang in RTL_LANGS else "ltr"
    base = settings.base_url.rstrip("/")

    sections = "".join(f"<h2>{sec[0]}</h2>{_blocks(sec[1:])}" for sec in page["sections"])
    alternates = "".join(
        f'<link rel="alternate" hreflang="{c}" href="{base}/{doc}?lang={c}">' for c in LANGS
    ) + f'<link rel="alternate" hreflang="x-default" href="{base}/{doc}?lang={DEFAULT_LANG}">'
    langs_nav = " · ".join(
        f'<a href="/{doc}?lang={c}" hreflang="{c}" lang="{c}"'
        + (' aria-current="true"><strong>' + LANG_NAMES[c] + "</strong></a>" if c == lang else f">{LANG_NAMES[c]}</a>")
        for c in LANGS
    )
    title = f"{page['title']} — Ticket Finder 24"
    return f"""<!DOCTYPE html>
<html lang="{lang}" dir="{direction}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<link rel="canonical" href="{base}/{doc}?lang={lang}">
{alternates}
<link rel="icon" type="image/svg+xml" href="/static/logo.svg">
<link rel="icon" type="image/png" href="/static/logo.png">
<link rel="apple-touch-icon" href="/static/apple-touch-icon.png">
<link rel="stylesheet" href="/static/legal.css">
</head>
<body>
<div class="wrap">
<a class="brand" href="/?lang={lang}"><img src="/static/logo.svg" alt="" width="32" height="32"> Ticket Finder 24</a>
<p class="muted langs" aria-label="{escape(meta['lang'])}">{langs_nav}</p>
<article>
<h1>{escape(page['title'])}</h1>
<p class="muted">{escape(meta['effective'])}: {escape(meta['date'])}</p>
{sections}
</article>
<p class="muted foot"><a href="/?lang={lang}">{escape(meta['home'])}</a> · <a href="/{other}?lang={lang}">{escape(meta[other])}</a></p>
</div>
</body>
</html>"""
