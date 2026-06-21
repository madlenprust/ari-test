from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List


PHASE_STYLES: Dict[str, Dict[str, str]] = {
    "read": {"icon": "👀", "ru": "прочитано", "en": "read"},
    "working": {"icon": "⏳", "ru": "в работе", "en": "working"},
    "memory": {"icon": "🧠", "ru": "память", "en": "memory"},
    "planning": {"icon": "🗺️", "ru": "план", "en": "planning"},
    "terminal": {"icon": "🛠", "ru": "инструмент", "en": "tool"},
    "verify": {"icon": "🔎", "ru": "проверка", "en": "verify"},
    "rethink": {"icon": "🤔", "ru": "переосмысление", "en": "rethink"},
    "retry": {"icon": "🔁", "ru": "повтор", "en": "retry"},
    "persist": {"icon": "📦", "ru": "сохранение", "en": "persist"},
    "done": {"icon": "✅", "ru": "готово", "en": "done"},
    "blocked": {"icon": "⛔", "ru": "остановка", "en": "stopped"},
    "need_user": {"icon": "❓", "ru": "нужен пользователь", "en": "need user"},
}


@dataclass
class ProgressEvent:
    phase: str
    detail: str = ""


@dataclass
class ProgressState:
    language: str = "ru"
    trail: List[str] = field(default_factory=list)
    current_phase: str = "read"
    detail: str = ""

    def advance(self, event: ProgressEvent) -> None:
        self.current_phase = event.phase
        self.detail = event.detail.strip()
        icon = PHASE_STYLES.get(event.phase, {}).get("icon", "•")
        if icon not in self.trail:
            self.trail.append(icon)

    def render(self) -> str:
        phase = PHASE_STYLES.get(self.current_phase, PHASE_STYLES["working"])
        label = phase.get(self.language, phase["en"])
        icons = " ".join(self.trail or [phase["icon"]])
        if self.detail:
            return "{0}\n{1} {2}: {3}".format(icons, phase["icon"], label, self.detail)
        return "{0}\n{1} {2}".format(icons, phase["icon"], label)


class ProgressEmitter:
    def __init__(self, callback=None) -> None:
        self.callback = callback

    def emit(self, phase: str, detail: str = "") -> None:
        if self.callback:
            self.callback(ProgressEvent(phase=phase, detail=detail))
