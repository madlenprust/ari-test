from __future__ import annotations

import re
from dataclasses import dataclass


CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")


@dataclass
class WorkingLanguageProfile:
    working_language: str = "en"
    response_language: str = "user"

    def detect_language(self, text: str) -> str:
        if CYRILLIC_RE.search(text):
            return "ru"
        return "en"

    def prepare_internal_task(self, user_text: str) -> str:
        source_language = self.detect_language(user_text)
        cleaned = " ".join(user_text.strip().split())
        if source_language == self.working_language:
            return cleaned
        return (
            "Work in English. User task provided in {0}. "
            "Preserve the original wording if translation is unavailable. "
            "Original task: {1}"
        ).format(source_language, cleaned)
