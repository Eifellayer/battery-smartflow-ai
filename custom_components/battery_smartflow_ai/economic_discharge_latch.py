"""Eifellayer: Ruhe zwischen Halten und Preis-Entladung innerhalb einer Planviertelstunde.

Der Kostenplan wird bei jedem Durchlauf neu gerechnet. Ist das Entladebudget
der laufenden Viertelstunde fast aufgebraucht, kippt der Plan durch kleine
Laständerungen zwischen ein paar Wattstunden Entladung und Halten hin und
her. Die Akkus schalten dann im Takt von Sekunden ab und wieder an.

Regel: Hat der Plan eine Preis-Entladung in einer Viertelstunde einmal auf
Halten beendet, bleibt es bis zum Ende dieser Viertelstunde beim Halten.
Laden bleibt erlaubt; ab der nächsten Viertelstunde gilt der Plan wieder
unverändert.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

SLOT_MINUTES = 15
DISCHARGE_THRESHOLD_W = -1.0
CHARGE_THRESHOLD_W = 1.0


def _slot_start(now: datetime) -> datetime:
    return now.replace(
        minute=now.minute - now.minute % SLOT_MINUTES, second=0, microsecond=0
    )


@dataclass
class LatchOutcome:
    power_w: float | None
    latched: bool
    released_at: datetime | None = None
    started: bool = False


class EconomicDischargeLatch:
    """Hält nach einem Entladeabbruch bis zum Ende der Planviertelstunde."""

    def __init__(self) -> None:
        self._slot: datetime | None = None
        self._was_discharging = False
        self._latched = False

    def apply(self, now: datetime, power_w: float | None) -> LatchOutcome:
        slot = _slot_start(now)
        if slot != self._slot:
            self._slot = slot
            self._was_discharging = False
            self._latched = False
        slot_end = slot + timedelta(minutes=SLOT_MINUTES)
        if power_w is None:
            # Ohne Plan entscheiden andere Regeln; der Zustand bleibt stehen.
            return LatchOutcome(None, self._latched, slot_end if self._latched else None)

        discharging = power_w <= DISCHARGE_THRESHOLD_W
        if self._latched:
            if discharging:
                return LatchOutcome(0.0, True, slot_end)
            return LatchOutcome(power_w, True, slot_end)

        started = False
        if self._was_discharging and not discharging and power_w < CHARGE_THRESHOLD_W:
            self._latched = True
            started = True
        self._was_discharging = discharging
        return LatchOutcome(
            power_w, self._latched, slot_end if self._latched else None, started
        )
