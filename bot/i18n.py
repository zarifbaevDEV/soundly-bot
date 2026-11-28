"""Localization helper — loads and serves translations."""

import json
import logging
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
_translations: Dict[str, Dict[str, str]] = {}


def load_locales() -> None:
    """Load all locale files from the locales directory."""
    global _translations
    for locale_file in LOCALES_DIR.glob("*.json"):
        lang = locale_file.stem
        try:
            with open(locale_file, "r", encoding="utf-8") as f:
                _translations[lang] = json.load(f)
            logger.info(f"Loaded locale: {lang}")
        except Exception as e:
            logger.error(f"Failed to load locale {lang}: {e}")


def t(key: str, lang: str = "uz", **kwargs) -> str:
    """
    Get a translated string.

    Args:
        key: Translation key.
        lang: Language code ('uz' or 'ru').
        **kwargs: Format arguments for the translation string.

    Returns:
        Translated string, or the key itself if not found.
    """
    translations = _translations.get(lang, _translations.get("uz", {}))
    text = translations.get(key, key)

    if kwargs:
        try:
            text = text.format(**kwargs)
        except (KeyError, IndexError):
            pass

    return text


def get_available_languages() -> list:
    """Get list of available language codes."""
    return list(_translations.keys())
