from __future__ import annotations

import difflib
import re
import unicodedata


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFD", text or "")
    text = "".join(char for char in text if unicodedata.category(char) != "Mn")
    text = text.lower()
    text = re.sub(r"[^a-z0-9ñü\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


class ExactWakeMatcher:
    """Match Spanish/English pronunciations that Whisper and Vosk produce."""

    ALIASES = {
        "jarvis", "jarbis", "jarves", "javis", "jarviz", "jarvez",
        "yarvis", "yarbis", "harvis", "jervis", "yervis",
    }
    FUZZY_ALIASES = {"carvis", "carbis", "garvis", "garviz", "jarpis", "pijarves", "jarbes"}

    @classmethod
    def match(cls, text: str) -> tuple[bool, str, str]:
        normalized = normalize_text(text)
        if not normalized:
            return False, "", ""
        tokens = normalized.split()
        for index, token in enumerate(tokens):
            matched = token in cls.ALIASES or token in cls.FUZZY_ALIASES
            if not matched and 4 <= len(token) <= 11:
                ratio = difflib.SequenceMatcher(None, token, "jarvis").ratio()
                if ratio >= 0.78:
                    matched = True
            if matched:
                remainder = " ".join(tokens[index + 1 :]).strip()
                return True, token, remainder
        compact = normalized.replace(" ", "")
        if "jarvis" in compact:
            position = compact.find("jarvis")
            remainder = compact[position + len("jarvis") :]
            return True, "jarvis", remainder
        return False, "", ""
