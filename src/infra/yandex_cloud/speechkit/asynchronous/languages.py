_LANGUAGE_CODES = {
    "ru": "ru-RU",
    "en": "en-US",
    "de": "de-DE",
    "fr": "fr-FR",
    "es": "es-ES",
    "it": "it-IT",
    "kk": "kk-KZ",
    "tr": "tr-TR",
    "uz": "uz-UZ",
    "fi": "fi-FI",
    "he": "he-IL",
    "nl": "nl-NL",
    "pl": "pl-PL",
    "pt": "pt-PT",
    "sv": "sv-SE",
}

_SUPPORTED = {code.lower(): code for code in (*_LANGUAGE_CODES.values(), "pt-BR")}


def resolve_language(language: str | None) -> str:
    if language is None:
        return "auto"

    normalized = language.strip().lower()

    if normalized in _LANGUAGE_CODES:
        return _LANGUAGE_CODES[normalized]

    if normalized in _SUPPORTED:
        return _SUPPORTED[normalized]

    raise ValueError(f"Unsupported SpeechKit language: {language}")


__all__ = ["resolve_language"]
