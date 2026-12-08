import pytest
from conftest import SLOT

from clinic import ScheduleError, normalize_phone


async def test_lists_only_free_slots(schedule):
    slots = await schedule.list_available_slots("dermatology", "2030-01-08")
    assert [f"{s.start:%H:%M}" for s in slots] == ["09:00", "10:30", "14:00", "16:30"]
    await schedule.book(SLOT, "Sara Ali", "0501234567")
    slots = await schedule.list_available_slots("dermatology", "2030-01-08")
    assert SLOT not in [s.slot_id for s in slots]


async def test_closed_on_sunday(schedule):
    assert await schedule.list_available_slots("dental", "2030-01-13") == []


@pytest.mark.parametrize(
    "department,day",
    [("cardiology", "2030-01-08"), ("dental", "tomorrow"), ("dental", "2030-01-01")],
)
async def test_rejects_bad_queries(schedule, department, day):
    with pytest.raises(ScheduleError):
        await schedule.list_available_slots(department, day)


async def test_no_double_booking_and_cancel_frees_the_slot(schedule):
    booking = await schedule.book(SLOT, "Sara Ali", "0501234567")
    with pytest.raises(ScheduleError):
        await schedule.book(SLOT, "Omar", "0507654321")
    # the ID as a transcript might render it
    await schedule.cancel(f" {booking.booking_id[:2].lower()}-{booking.booking_id[2:]} ")
    with pytest.raises(ScheduleError):
        await schedule.cancel(booking.booking_id)
    await schedule.book(SLOT, "Omar", "0507654321")


def test_phone_normalisation_handles_arabic_digits():
    assert normalize_phone("+971 50-123-4567") == "+971501234567"
    assert normalize_phone("٠٥٠١٢٣٤٥٦٧") == "0501234567"
    with pytest.raises(ScheduleError):
        normalize_phone("12ab")
