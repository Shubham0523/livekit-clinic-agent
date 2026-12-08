"""Tool functions called directly, plus logging and wiring checks."""

import logging
from types import SimpleNamespace
from typing import get_args

import pytest
from conftest import SLOT
from livekit import rtc
from livekit.agents import ToolError, llm
from livekit.agents.testing import fake_job_context

import agent
from clinic import DEPARTMENTS


def context():
    history = llm.ChatContext.empty()
    history.add_message(role="user", content="I'd like to book")
    return SimpleNamespace(
        session=SimpleNamespace(history=history), disallow_interruptions=lambda: None
    )


async def test_booking_needs_a_new_caller_turn(schedule, caplog):
    caplog.set_level(logging.INFO)
    clinic_agent, ctx = agent.ClinicAgent(schedule), context()
    args = (ctx, SLOT, "Sara Ali", "050 123 4567")

    # the model calling twice within one turn must not book
    for _ in range(2):
        assert "NOT BOOKED YET" in await clinic_agent.book_appointment(*args)
    ctx.session.history.add_message(role="user", content="yes")
    assert "Booking ID BK" in await clinic_agent.book_appointment(*args)

    assert "***567" in caplog.text
    assert "0501234567" not in caplog.text and "050 123 4567" not in caplog.text


async def test_changed_details_must_be_confirmed_again(schedule):
    clinic_agent, ctx = agent.ClinicAgent(schedule), context()
    await clinic_agent.book_appointment(ctx, SLOT, "Sara Ali", "0501234567")
    ctx.session.history.add_message(role="user", content="no, the number ends in 8")
    result = await clinic_agent.book_appointment(ctx, SLOT, "Sara Ali", "0501234568")
    assert "NOT BOOKED YET" in result


async def test_schedule_errors_become_tool_errors(schedule):
    clinic_agent = agent.ClinicAgent(schedule)
    with pytest.raises(ToolError):
        await clinic_agent.list_available_slots(context(), "dental", "soon")
    with pytest.raises(ToolError):
        await clinic_agent.book_appointment(context(), "nope", "Sara", "0501234567")
    with pytest.raises(ToolError):
        await clinic_agent.cancel_appointment(context(), "BK000000")


async def test_list_and_cancel(schedule):
    clinic_agent = agent.ClinicAgent(schedule)
    booking = await schedule.book(SLOT, "Sara Ali", "0501234567")
    assert "cancelled" in await clinic_agent.cancel_appointment(context(), booking.booking_id)
    slots = await clinic_agent.list_available_slots(context(), "dermatology", "2030-01-08")
    assert slots[0] == {"slot_id": SLOT, "time": "09:00"}


async def test_transfer_never_claims_success_without_a_sip_caller(schedule):
    clinic_agent = agent.ClinicAgent(schedule, "tel:+97140000000")
    assert "NOT TRANSFERRED" in await clinic_agent.transfer_to_human(context(), "billing")
    with fake_job_context():
        assert "NOT TRANSFERRED" in await clinic_agent.transfer_to_human(context(), "billing")


async def test_transfer_for_a_sip_caller(schedule):
    """The fake job context stubs the SIP API call, so no real transfer is exercised."""
    caller = SimpleNamespace(kind=rtc.ParticipantKind.PARTICIPANT_KIND_SIP, identity="sip_1")
    room = SimpleNamespace(
        name="call", remote_participants={"sip_1": caller}, on=lambda *_: None
    )
    ctx = context()

    async def wait_for_playout():
        pass

    ctx.wait_for_playout = wait_for_playout
    clinic_agent = agent.ClinicAgent(schedule, "tel:+97140000000")
    with fake_job_context(room=room):
        assert await clinic_agent.transfer_to_human(ctx, "billing") == "Transferred."


def test_tool_departments_match_the_schedule():
    assert get_args(agent.Department) == DEPARTMENTS


def test_framework_pii_log_attributes_are_redacted():
    record = logging.makeLogRecord({"lk.pii.arguments": '{"phone": "0501234567"}'})
    assert agent.RedactPII().filter(record)
    assert record.__dict__["lk.pii.arguments"] == "[redacted]"


async def test_session_builds_with_dummy_keys(monkeypatch):
    """Constructs the real plugins (no network): catches wrong constructor arguments."""
    monkeypatch.setenv("OPENAI_API_KEY", "dummy")
    monkeypatch.setenv("ELEVEN_API_KEY", "dummy")
    session = agent.build_session()
    assert session.stt.capabilities.streaming
    await session.aclose()
