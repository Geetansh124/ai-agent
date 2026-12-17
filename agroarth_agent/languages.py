from contextvars import ContextVar


DEFAULT_LANGUAGE = "en"
LANGUAGES = {
    "en": ("English", "en-IN"),
    "hi": ("Hindi", "hi"),
    "bn": ("Bengali", "bn"),
    "te": ("Telugu", "te"),
    "mr": ("Marathi", "mr"),
    "ta": ("Tamil", "ta"),
}

reply_language: ContextVar[str] = ContextVar("reply_language", default="")


def language_instruction() -> str:
    language = LANGUAGES.get(reply_language.get())
    if language is None:
        return ""
    return (f" The user selected {language[0]}. Reply in {language[0]} even when the input or evidence "
            "uses another language. Preserve product names, PDF filenames, and direct source quotations.")
