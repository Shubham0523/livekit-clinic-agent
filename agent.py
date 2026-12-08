"""Bilingual (English / Arabic) appointment line for a Dubai outpatient clinic.

Run with the LiveKit Agents CLI:  python agent.py console  |  python agent.py dev
"""

import logging
import os
from typing import Literal

from dotenv import load_dotenv
from livekit import rtc
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    JobContext,
    RunContext,
    ToolError,
    cli,
    function_tool,
    get_job_context,
    inference,
)
from livekit.plugins import elevenlabs, openai

from clinic import InMemorySchedule, ScheduleError

load_dotenv()
logger = logging.getLogger("clinic-agent")

Department = Literal["general_practice", "dermatology", "pediatrics", "dental"]

GREETING = (
    "Hello, you've reached the clinic's appointment line. How can I help you? "
    "مرحباً، معكم خط المواعيد في العيادة. كيف يمكنني مساعدتك؟"
)

INSTRUCTIONS = """\
You are the phone receptionist for an outpatient clinic in Dubai. You only handle
appointments: finding slots, booking, cancelling, and transferring to a person.

Language: reply in the language of the caller's latest message, English or Arabic.
If they switch, switch with them. Keep replies short and natural for speech: no lists,
no markdown. Never read slot IDs aloud.

Medical safety: never give medical advice, diagnosis, triage or medication guidance,
even if asked repeatedly. Say that a doctor needs to answer that and offer to book one.
If anything sounds like an emergency (chest pain, trouble breathing, heavy bleeding,
loss of consciousness, stroke signs, a seizure, thoughts of self-harm), immediately tell
the caller to hang up and call 998, the ambulance number. Do this before anything else.

Booking: collect department, date, time, patient name and phone number.
book_appointment does not book on the first call: it returns the details. Read all of
them back and ask the caller to confirm. Call it again with the same details only after
the caller says yes. After booking, give the booking ID digit by digit.
Before cancelling, repeat the booking ID and ask the caller to confirm.

Never invent slots or booking IDs. Never say something was booked, cancelled or
transferred unless the tool result says so.

Today is {today} (Dubai time).
"""


def mask_phone(phone: str) -> str:
    return "***" + phone[-3:]


class RedactPII(logging.Filter):
    """livekit-agents puts transcripts and tool arguments (so also phone numbers) in
    `lk.pii.*` log record attributes. Blank them before a handler formats the record."""

    def filter(self, record: logging.LogRecord) -> bool:
        for key in list(record.__dict__):
            if key.startswith("lk.pii."):
                record.__dict__[key] = "[redacted]"
        return True


class ClinicAgent(Agent):
    def __init__(self, schedule: InMemorySchedule, transfer_to: str | None = None) -> None:
        super().__init__(instructions=INSTRUCTIONS.format(today=f"{schedule.now():%A %Y-%m-%d}"))
        self._schedule = schedule
        self._transfer_to = transfer_to
        # (booking details, ID of the caller message during which they were proposed)
        self._pending: tuple[tuple[str, str, str], str | None] | None = None

    async def on_enter(self) -> None:
        # fixed text rather than generate_reply(), so both languages are always spoken
        self.session.say(GREETING)

    @function_tool
    async def list_available_slots(
        self, context: RunContext, department: Department, date: str
    ) -> list[dict[str, str]] | str:
        """List free appointment slots.

        Args:
            department: Clinic department.
            date: Day to search, as YYYY-MM-DD.
        """
        try:
            slots = await self._schedule.list_available_slots(department, date)
        except ScheduleError as e:
            raise ToolError(str(e)) from None
        if not slots:
            return "No free slots on that date. Offer another day."
        return [{"slot_id": s.slot_id, "time": f"{s.start:%H:%M}"} for s in slots]

    @function_tool
    async def book_appointment(
        self, context: RunContext, slot_id: str, patient_name: str, phone: str
    ) -> str:
        """Book a slot. The first call only returns the details to read back to the caller.
        Call again with the same details after the caller confirms.

        Args:
            slot_id: A slot_id returned by list_available_slots.
            patient_name: The patient's full name.
            phone: Contact phone number.
        """
        try:
            slot, name, number = await self._schedule.check_booking(slot_id, patient_name, phone)
            details = (slot_id, name, number)
            turn = next(
                (m.id for m in reversed(context.session.history.messages()) if m.role == "user"),
                None,
            )
            # Enforced here and not only in the prompt: the caller must have had a turn
            # between the details being proposed and the booking being made.
            if self._pending is None or self._pending[0] != details:
                self._pending = (details, turn)
            if self._pending[1] == turn:
                return (
                    f"NOT BOOKED YET. Read back and ask the caller to confirm: {slot.department} "
                    f"on {slot.start:%A %d %B at %H:%M}, patient {name}, phone {number}."
                )
            context.disallow_interruptions()  # don't drop a booking half-way
            booking = await self._schedule.book(*details)
        except ScheduleError as e:
            raise ToolError(str(e)) from None
        self._pending = None
        logger.info("booked %s for phone %s", booking.booking_id, mask_phone(booking.phone))
        return (
            f"Booked. Booking ID {booking.booking_id}: {slot.department} "
            f"on {slot.start:%A %d %B at %H:%M}."
        )

    @function_tool
    async def cancel_appointment(self, context: RunContext, booking_id: str) -> str:
        """Cancel a booking, after the caller has confirmed they want to.

        Args:
            booking_id: The booking ID, for example BK123456.
        """
        context.disallow_interruptions()
        try:
            booking = await self._schedule.cancel(booking_id)
        except ScheduleError as e:
            raise ToolError(str(e)) from None
        logger.info("cancelled %s", booking.booking_id)
        return f"Booking {booking.booking_id} is cancelled."

    @function_tool
    async def transfer_to_human(self, context: RunContext, reason: str) -> str:
        """Transfer the call to a human receptionist. Tell the caller before calling this.

        Args:
            reason: Short reason for the transfer.
        """
        # `reason` may contain health information: it is deliberately not logged
        unavailable = (
            "NOT TRANSFERRED: no transfer is possible on this call. Apologise and ask the "
            "caller to ring the clinic's reception. For an emergency they must call 998."
        )
        try:
            job = get_job_context()
        except RuntimeError:  # not running inside a LiveKit job
            return unavailable
        caller = next(
            (
                p
                for p in job.room.remote_participants.values()
                if p.kind == rtc.ParticipantKind.PARTICIPANT_KIND_SIP
            ),
            None,
        )
        if caller is None or not self._transfer_to:
            logger.warning("transfer requested but there is no SIP caller or CLINIC_TRANSFER_TO")
            return unavailable

        context.disallow_interruptions()
        await context.wait_for_playout()  # let "I'll transfer you" finish first
        try:
            await job.transfer_sip_participant(caller, self._transfer_to)
        except Exception:
            logger.exception("SIP transfer failed")
            return unavailable
        return "Transferred."


def build_session() -> AgentSession:
    voice_id = os.getenv("ELEVEN_VOICE_ID")
    return AgentSession(
        # Scribe auto-detects the spoken language. Deepgram's "multi" mode is not used
        # because, as far as we know, its language list does not include Arabic.
        stt=elevenlabs.STT(model="scribe_v2_realtime", tag_audio_events=False),
        llm=openai.LLM(model=os.getenv("LLM_MODEL", "gpt-4.1")),
        tts=elevenlabs.TTS(
            model="eleven_flash_v2_5",
            **({"voice_id": voice_id} if voice_id else {}),
        ),
        # Run turn detection and interruption handling on this machine. In dev/hosted mode
        # the defaults send call audio to LiveKit's hosted models (data residency).
        turn_handling={
            "turn_detection": inference.TurnDetector(version="v1-mini"),
            "interruption": {"mode": "vad"},
        },
    )


server = AgentServer()


@server.rtc_session()
async def entrypoint(ctx: JobContext) -> None:
    redact = RedactPII()
    for handler in logging.getLogger().handlers:
        handler.addFilter(redact)

    await build_session().start(
        agent=ClinicAgent(InMemorySchedule(), os.getenv("CLINIC_TRANSFER_TO")),
        room=ctx.room,
        record=False,  # no audio/transcript upload until consent and residency are settled
    )


if __name__ == "__main__":
    cli.run_app(server)
