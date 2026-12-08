# livekit-clinic-agent

A bilingual (Arabic/English) appointment line for a Dubai clinic, built on LiveKit Agents.

It greets in both languages, is instructed to reply in the caller's language, and can list
slots, book, cancel, and hand the call to a person (`list_available_slots`,
`book_appointment`, `cancel_appointment`, `transfer_to_human`). The schedule is demo data
held in memory. **This is an onboarding example, not production software.**

**How it was built:** Claude Code wrote it in one run of [devin-dispatch](https://github.com/Shubham0523/devin-dispatch) (about $1 API-equivalent, 6 minutes). I reviewed the code, re-ran the tests and checked a fresh install. The review notes are in [devin-dispatch/pilot/fde-livekit-demo-claude-code](https://github.com/Shubham0523/devin-dispatch/blob/main/pilot/fde-livekit-demo-claude-code/REVIEW.md).

## Run it

Python 3.12 is what was tested.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env              # add OPENAI_API_KEY and ELEVEN_API_KEY
python agent.py console           # talk through your mic and speakers
python agent.py console --text    # type instead
python agent.py dev               # also needs the LIVEKIT_* keys
pytest                            # no keys needed
```

livekit-agents 1.9.1 marks `python agent.py console` as deprecated in favour of
`lk agent console` (LiveKit CLI).

For phone calls you also need a LiveKit SIP trunk and dispatch rule (not included), call
transfer enabled on the trunk provider, and `CLINIC_TRANSFER_TO`.

## Architecture

```
caller -> LiveKit room -> VAD + turn detector (local) -> ElevenLabs Scribe STT
       -> OpenAI LLM + 4 tools -> ElevenLabs Flash v2.5 TTS -> caller
tools  -> clinic.py (InMemorySchedule; replace with your booking/EHR API)
```

- `agent.py`: prompt, tools, guardrails, session setup. `clinic.py`: schedule rules.
- **Medical advice and emergencies (998):** prompt only.
- **Confirm before booking:** also enforced in code. `book_appointment` books only when
  called with the same details again after a further caller message. It cannot tell
  whether that message was actually a "yes". Cancelling is confirmed by prompt only.
- **Phone numbers in logs:** our log lines show the last three digits. The framework's
  `lk.pii.*` log fields (transcripts, tool arguments and outputs) are blanked entirely.
- **Data leaving the machine:** audio goes to ElevenLabs, conversation text (including
  names and phone numbers) to OpenAI and ElevenLabs, and call media through your LiveKit
  server. Session recording upload is off (`record=False`).

## What was and wasn't verified

Verified offline against livekit-agents 1.9.1:

- `pytest`: 19 tests covering the schedule rules, the tool functions, Arabic-Indic digit
  phone numbers, log redaction, and construction of the real plugins with dummy keys.
- Behaviour tests run a real `AgentSession` with `run()`/`expect` and a **scripted** LLM:
  greeting text, tool registration and execution, and the confirmation gate.
- `python -c "import agent"` works without keys.
- A fresh `pip install -r requirements.txt` on Python 3.12, followed by the 19 tests (checked in review).

One manual run of `python agent.py console --text` with dummy keys (this one did reach
ElevenLabs, which rejected the key): the worker and job started, and the ElevenLabs error
log showed its `lk.pii.data` field redacted.

**Not verified (needs real keys, a microphone or a phone line):**

- Any real conversation. Whether the model replies in the right language, refuses medical
  advice, redirects emergencies to 998 or reads details back is **untested**.
- Arabic speech recognition and voice quality, Gulf dialects, Arabic/English code
  switching, and how the default ElevenLabs voice sounds in Arabic.
- That the chosen STT/TTS models accept these settings server-side, and turn detection and
  interruptions on live audio.
- SIP transfer. The test stubs the transfer API call.
- `python agent.py dev` against a LiveKit server.
- Log redaction across all plugin and SDK logs during a real call. The console UI itself
  still shows the conversation on screen.

## Known limits

- Each call runs in its own job with its own schedule, so **bookings do not persist
  between calls**: a booking cannot be cancelled on a later call, and two calls can take
  the same slot. A real backend fixes this and must make `book` atomic.
- Anyone who gives a booking ID can cancel it. There is no caller verification.
- The transfer reason is not passed to the human who picks up.
- Departments, hours (closed Sundays) and the 14-day window are made up.

## What I'd ask the customer before production

1. **Data residency:** must audio, transcripts and patient data stay in the UAE? UAE health
   data law restricts moving health data abroad, and DHA has its own rules. Which LiveKit,
   STT, LLM and TTS regions or self-hosted options are acceptable?
2. **PDPL and health data law:** which apply to you (including free zone regimes such as
   DHCC), what is the lawful basis, retention period and deletion process, and will each
   vendor sign a data processing agreement with zero retention?
3. **EHR integration:** which system is the source of truth for slots and patients, what API
   does it offer (HL7 FHIR?), is NABIDH involved, and how is a patient identified?
4. **Call recording consent:** do you record? What notice must play, in which languages, and
   what happens if the caller refuses?
5. Who answers transfers, during which hours, and what happens when nobody does?
6. Who signs off the emergency and medical-advice wording, in both languages?
7. Which Arabic dialects and other languages (Hindi, Urdu, Tagalog) do callers use?
