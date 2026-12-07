"""Переводы лежат в app/static/i18n/<lang>.json и используются и сайтом, и письмами."""
import json
from functools import lru_cache
from pathlib import Path

I18N_DIR = Path(__file__).parent / "static" / "i18n"
LANGS = ("en", "ru", "es", "de", "fr", "pt", "tr", "ar", "zh", "ms")
DEFAULT_LANG = "en"
RTL_LANGS = {"ar"}


@lru_cache(maxsize=None)
def _load(lang: str) -> dict[str, str]:
    path = I18N_DIR / f"{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def t(lang: str, key: str, **kwargs) -> str:
    s = _load(lang).get(key) or _load(DEFAULT_LANG).get(key) or key
    for k, v in kwargs.items():
        s = s.replace("{" + k + "}", str(v))
    return s
