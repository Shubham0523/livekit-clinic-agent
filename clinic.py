"""In-memory clinic schedule.

To connect a real booking system / EHR, write a class with the same `now` attribute and
async methods (list_available_slots, check_booking, book, cancel) and pass it to
ClinicAgent. Raise ScheduleError for anything the caller can be told about.
"""

import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

DUBAI = ZoneInfo("Asia/Dubai")
DEPARTMENTS = ("general_practice", "dermatology", "pediatrics", "dental")
TIMES = (time(9, 0), time(10, 30), time(14, 0), time(16, 30))
DAYS_AHEAD = 14


class ScheduleError(Exception):
    pass


@dataclass(frozen=True)
class Slot:
    slot_id: str
    department: str
    start: datetime


@dataclass(frozen=True)
class Booking:
    booking_id: str
    slot: Slot
    patient_name: str
    phone: str


def normalize_phone(phone: str) -> str:
    """Strip separators and convert Arabic-Indic digits to ASCII."""
    ascii_digits = "".join(str(int(c)) if c.isdecimal() else c for c in phone)
    cleaned = re.sub(r"[\s\-().]", "", ascii_digits)
    if not re.fullmatch(r"\+?[0-9]{7,15}", cleaned):
        raise ScheduleError("That phone number is not valid. Ask the caller to repeat it.")
    return cleaned


class InMemorySchedule:
    def __init__(self, now: Callable[[], datetime] = lambda: datetime.now(DUBAI)) -> None:
        self.now = now
        self._bookings: dict[str, Booking] = {}
        self._slots: dict[str, Slot] = {}
        today = now().date()
        for offset in range(DAYS_AHEAD):
            day = today + timedelta(days=offset)
            if day.weekday() == 6:  # the demo clinic is closed on Sundays
                continue
            for department in DEPARTMENTS:
                for t in TIMES:
                    start = datetime.combine(day, t, DUBAI)
                    slot_id = f"{department}-{start:%Y%m%d-%H%M}"
                    self._slots[slot_id] = Slot(slot_id, department, start)

    def _is_free(self, slot: Slot) -> bool:
        taken = any(b.slot.slot_id == slot.slot_id for b in self._bookings.values())
        return not taken and slot.start > self.now()

    async def list_available_slots(self, department: str, day: str) -> list[Slot]:
        if department not in DEPARTMENTS:
            raise ScheduleError(f"Unknown department. Choose one of: {', '.join(DEPARTMENTS)}.")
        try:
            wanted = date.fromisoformat(day)
        except ValueError:
            raise ScheduleError("The date must be in YYYY-MM-DD format.") from None
        if wanted < self.now().date():
            raise ScheduleError("That date is in the past.")
        return [
            s
            for s in self._slots.values()
            if s.department == department and s.start.date() == wanted and self._is_free(s)
        ]

    async def check_booking(
        self, slot_id: str, patient_name: str, phone: str
    ) -> tuple[Slot, str, str]:
        """Validate a booking request without booking it. Returns the cleaned details."""
        slot = self._slots.get(slot_id)
        if slot is None or not self._is_free(slot):
            raise ScheduleError("That slot is not available. List the available slots again.")
        name = " ".join(patient_name.split())
        if not name:
            raise ScheduleError("The patient's name is missing.")
        return slot, name, normalize_phone(phone)

    async def book(self, slot_id: str, patient_name: str, phone: str) -> Booking:
        # no real I/O between the availability check and the write, so no double booking
        slot, name, number = await self.check_booking(slot_id, patient_name, phone)
        booking_id = f"BK{secrets.randbelow(1_000_000):06d}"
        while booking_id in self._bookings:
            booking_id = f"BK{secrets.randbelow(1_000_000):06d}"
        booking = Booking(booking_id, slot, name, number)
        self._bookings[booking_id] = booking
        return booking

    async def cancel(self, booking_id: str) -> Booking:
        key = re.sub(r"[\s\-]", "", booking_id).upper()
        booking = self._bookings.pop(key, None)
        if booking is None:
            raise ScheduleError("No booking was found with that ID.")
        return booking
