from __future__ import annotations

from .models import PlanStep


class CheapVerifier:
    """Small, deterministic gate before spending more reasoning budget."""

    def verify(self, step: PlanStep, observation: str) -> bool:
        lowered = observation.lower()
        if "exit=0" in lowered and "stderr:" not in lowered:
            return True
        if "completed" in lowered or "verified" in lowered:
            return True
        if step.verification_hint and any(word in lowered for word in ("found", "created", "updated")):
            return True
        return False
