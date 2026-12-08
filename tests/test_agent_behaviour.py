"""Drives ClinicAgent through a real AgentSession using AgentSession.run() and .expect.

The LLM is scripted, so this tests the agent's wiring (greeting, tool schemas, tool
execution, the confirmation gate), NOT what a real model would choose to do or say.
No fake LLM was found in the installed livekit-agents 1.9.1, hence the one below.
"""

import json
import logging

from conftest import SLOT
from livekit.agents import DEFAULT_API_CONNECT_OPTIONS, AgentSession, llm

from agent import GREETING, ClinicAgent, RedactPII


class ScriptedLLM(llm.LLM):
    """Each chat() call plays the next step: a str reply or a (tool, args) call."""

    def __init__(self, *steps):
        super().__init__()
        self.steps = list(steps)
        self.tool_names: set[str] = set()

    def chat(self, *, chat_ctx, tools=None, conn_options=DEFAULT_API_CONNECT_OPTIONS, **_):
        self.tool_names = {t.info.name for t in tools or []}
        return ScriptedStream(self, chat_ctx=chat_ctx, tools=tools or [], conn_options=conn_options)


class ScriptedStream(llm.LLMStream):
    async def _run(self):
        step = self._llm.steps.pop(0)
        if isinstance(step, str):
            delta = llm.ChoiceDelta(role="assistant", content=step)
        else:
            name, args = step
            call = llm.FunctionToolCall(
                name=name, arguments=json.dumps(args), call_id=f"call_{len(self._llm.steps)}"
            )
            delta = llm.ChoiceDelta(role="assistant", tool_calls=[call])
        self._event_ch.send_nowait(llm.ChatChunk(id="scripted", delta=delta))


async def test_greets_in_both_languages(schedule):
    async with ScriptedLLM() as model, AgentSession(llm=model) as session:
        await session.start(ClinicAgent(schedule), capture_run=True)
        assert [m.text_content for m in session.history.messages()] == [GREETING]


async def test_framework_logs_do_not_leak_the_phone_number(schedule, caplog):
    """The framework's own DEBUG logs of tool calls pass through RedactPII."""
    caplog.set_level(logging.DEBUG)
    caplog.handler.addFilter(RedactPII())
    book = ("book_appointment", {"slot_id": SLOT, "patient_name": "Sara", "phone": "0501234567"})

    async with ScriptedLLM(book, "Confirm?") as model, AgentSession(llm=model) as session:
        await session.start(ClinicAgent(schedule))
        await session.run(user_input="my number is 0501234567")

    everything = [str(record.__dict__) for record in caplog.records]
    assert any("lk.pii." in line for line in everything), "expected framework PII logs"
    assert not [line for line in everything if "0501234567" in line]


async def test_books_only_after_the_caller_confirms(schedule):
    book = ("book_appointment", {"slot_id": SLOT, "patient_name": "Sara", "phone": "0501234567"})
    script = (book, "Shall I confirm?", book, "Booked.")

    async def free_slots():
        return len(await schedule.list_available_slots("dermatology", "2030-01-08"))

    async with ScriptedLLM(*script) as model, AgentSession(llm=model) as session:
        await session.start(ClinicAgent(schedule))

        result = await session.run(user_input="Book me dermatology tomorrow at 9")
        result.expect.next_event().is_function_call(name="book_appointment")
        output = result.expect.next_event().is_function_call_output(is_error=False)
        assert "NOT BOOKED YET" in output.event().item.output
        result.expect.next_event().is_message(role="assistant")
        assert await free_slots() == 4

        result = await session.run(user_input="نعم، أكد الحجز")
        result.expect.next_event().is_function_call(name="book_appointment")
        output = result.expect.next_event().is_function_call_output(is_error=False)
        assert "Booking ID BK" in output.event().item.output
        assert await free_slots() == 3

        assert model.tool_names == {
            "list_available_slots",
            "book_appointment",
            "cancel_appointment",
            "transfer_to_human",
        }
