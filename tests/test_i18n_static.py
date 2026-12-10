"""app/i18n.py, app/legal.py и статика: переводы, юридические тексты, HTML, sitemap, robots."""
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from app import i18n, legal

STATIC = Path(i18n.__file__).parent / "static"
EN = json.loads((STATIC / "i18n" / "en.json").read_text(encoding="utf-8"))
OTHER = [l for l in i18n.LANGS if l != "en"]


def placeholders(s: str) -> set[str]:
    return set(re.findall(r"\{(\w+)\}", s))


# ---------------- i18n ----------------

def test_t_and_fallback():
    assert i18n.t("ru", "ui.btn") == "Начать поиск"
    assert i18n.t("xx", "ui.btn") == "Start tracking"            # неизвестный язык → английский
    assert i18n.t("en", "no.such.key") == "no.such.key"
    assert i18n.t("en", "ui.flexn", n=3) == "± 3 days"


@pytest.mark.parametrize("lang", OTHER)
def test_ui_translations_complete(lang):
    data = json.loads((STATIC / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
    assert set(EN) - set(data) == set(), "не хватает ключей"
    assert set(data) - set(EN) == set(), "лишние ключи"
    for k, v in EN.items():
        assert placeholders(data[k]) == placeholders(v), k
        assert data[k].strip(), k


def test_index_html_keys_exist():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    keys = set(re.findall(r'data-i[hpa]?="([^"]+)"', html))
    js_keys = set(re.findall(r'tr\("([a-z_]+\.[a-z0-9_]+)"', html))
    missing = sorted(k for k in keys | js_keys if k not in EN)
    assert missing == []


def test_error_codes_translated():
    """Все коды ошибок из schemas.py и main.py есть в переводах err.<код>."""
    src = (Path(i18n.__file__).parent / "schemas.py").read_text() + (Path(i18n.__file__).parent / "main.py").read_text()
    codes = set(re.findall(r'ValueError\("(\w+)"\)', src)) | set(re.findall(r'detail="(\w+)"', src))
    codes -= {"forbidden", "bad_json", "not_found", "invalid_link"}       # служебные, сайт их не показывает
    assert sorted(c for c in codes if f"err.{c}" not in EN) == []


# ---------------- legal ----------------

@pytest.mark.parametrize("lang", i18n.LANGS)
def test_legal_structure_same_as_en(lang):
    en = json.loads((STATIC / "legal" / "en.json").read_text(encoding="utf-8"))
    d = json.loads((STATIC / "legal" / f"{lang}.json").read_text(encoding="utf-8"))
    assert set(d["meta"]) == set(en["meta"])
    for doc in legal.DOCS:
        assert len(d[doc]["sections"]) == len(en[doc]["sections"])
        for a, b in zip(d[doc]["sections"], en[doc]["sections"]):
            assert [type(x).__name__ for x in a] == [type(x).__name__ for x in b]


@pytest.mark.parametrize("q, header, expected", [
    ("ru", None, "ru"), ("RU", None, "ru"), (None, "de-AT,de;q=0.9", "de"), (None, "en;q=0.1, ar;q=0.8", "ar"),
    (None, "ja, ko", "en"), (None, None, "en"), ("xx", "pt-BR", "pt"), (None, "fr;q=abc, tr", "tr"),
])
def test_pick_lang(q, header, expected):
    assert legal.pick_lang(q, header) == expected


@pytest.mark.parametrize("lang", i18n.LANGS)
@pytest.mark.parametrize("doc", legal.DOCS)
def test_render_all(lang, doc):
    html = legal.render(doc, lang)
    assert html.startswith("<!DOCTYPE html>") and f'<html lang="{lang}"' in html
    assert html.count('rel="alternate"') == len(i18n.LANGS) + 1
    assert f'<link rel="canonical" href="https://ticketfinder24.com/{doc}?lang={lang}">' in html
    assert 'aria-current="true"' in html and "<h2>" in html and "<ul>" in html


def test_legal_load_fallback(monkeypatch):
    legal._load.cache_clear()
    assert legal._load("xx") == legal._load("en")


def test_blocks():
    assert legal._blocks(["a", ["b", "c"]]) == "<p>a</p><ul><li>b</li><li>c</li></ul>"


# ---------------- статические файлы ----------------

def test_sitemap_and_robots():
    root = ET.fromstring((STATIC / "sitemap.xml").read_text())
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    locs = [e.text for e in root.findall("s:url/s:loc", ns)]
    assert locs == ["https://ticketfinder24.com/", "https://ticketfinder24.com/flight-price-alerts",
                    "https://ticketfinder24.com/privacy", "https://ticketfinder24.com/terms"]
    assert "Sitemap: https://ticketfinder24.com/sitemap.xml" in (STATIC / "robots.txt").read_text()


@pytest.mark.parametrize("page", ["index.html", "flight-price-alerts.html"])
def test_json_ld_valid(page):
    html = (STATIC / page).read_text(encoding="utf-8")
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert blocks
    for b in blocks:
        assert "@graph" in json.loads(b)


def test_faq_jsonld_matches_page():
    html = (STATIC / "flight-price-alerts.html").read_text(encoding="utf-8")
    data = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1))
    faq = next(x for x in data["@graph"] if x["@type"] == "FAQPage")
    visible = re.findall(r"<summary>(.*?)</summary>", html)
    assert [q["name"] for q in faq["mainEntity"]] == visible


@pytest.mark.parametrize("page", ["index.html", "flight-price-alerts.html"])
def test_static_files_referenced_exist(page):
    """Каждый /static/... из страницы должен лежать на диске (логотипы партнёров, иконки)."""
    html = (STATIC / page).read_text(encoding="utf-8")
    refs = set(re.findall(r'"/static/([^"?#]+)"', html))
    missing = sorted(r for r in refs if not (STATIC / r).exists() and not r.startswith("i18n/${"))
    assert missing == []


def test_partner_links_sponsored():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    for a in re.findall(r'<a class="pcard"[^>]*>', html):
        assert 'rel="sponsored noopener noreferrer"' in a and 'target="_blank"' in a


def test_old_static_legal_pages_removed():
    """По CHANGES.md файлы static/privacy.html и static/terms.html больше не нужны."""
    assert not (STATIC / "privacy.html").exists() and not (STATIC / "terms.html").exists()
