from __future__ import annotations

from collections import Counter
from typing import Iterable, List

from .memory import MemoryStore
from .models import ExecutionEvent, UpgradeProposal


class UpgradeManager:
    def __init__(self, store: MemoryStore) -> None:
        self.store = store

    def learn_from_events(self, events: Iterable[ExecutionEvent]) -> List[UpgradeProposal]:
        failures = [event for event in events if event.status == "failed"]
        signatures = Counter(self._signature(event.observation) for event in failures)
        existing = {proposal.signature for proposal in self.store.list_upgrade_proposals(status="pending")}
        proposals: List[UpgradeProposal] = []

        for signature, count in signatures.items():
            if count < 2:
                continue
            if signature in existing:
                continue
            proposals.append(
                self.store.create_upgrade_proposal(
                    signature=signature,
                    reason="Repeated failure signature seen {0} times".format(count),
                    suggested_change=(
                        "Add a narrower tool policy, a preflight check, or a targeted recovery routine "
                        "for this failure mode before the next autonomous run."
                    ),
                )
            )
        return proposals

    def pending(self) -> List[UpgradeProposal]:
        return self.store.list_upgrade_proposals(status="pending")

    @staticmethod
    def _signature(observation: str) -> str:
        words = observation.lower().split()
        return " ".join(words[:8]).strip() or "unknown-failure"
