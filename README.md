# wappagent

WhatsApp business conversation flows — order booking, appointments, and support triage — with a webhook parser, slot-filling state machine, and tests.

**Transport is simulated.** There is no live WhatsApp sending, no Meta API calls, and no credentials anywhere in this repo. Inbound messages are fabricated payloads in Meta's documented webhook shape; outbound replies are API-shaped payload dicts that are returned or printed, never sent. Connecting it to the real Cloud API means adding an HTTP sender and a webhook endpoint around the engine, which is deliberately out of scope here.

## What it does

- **Webhook parser** (`wappagent/parser.py`) — parses `object/entry/changes/value` deliveries: text, template button, interactive button/list replies, media captions, and delivery statuses (`sent`/`delivered`/`read`/`failed`). Malformed pieces are collected as errors instead of dropping a whole batched delivery.
- **Intent detection** (`wappagent/intent.py`) — deterministic weighted phrase scoring over 12 intents (greeting, order, appointment, support, pricing, hours, location, cancel, human, thanks, goodbye, unknown), with priority rules for collisions: "cancel my appointment" is a cancellation, "talk to a human about my order" is a handoff.
- **Conversation engine** (`wappagent/engine.py`) — three slot-filling flows (order: item/quantity/name/address; appointment: service/date/time/name; support: issue/urgency/name) with opportunistic multi-slot extraction ("book a haircut tomorrow at 3pm" fills three slots at once), per-slot validation with re-prompts, and a confirm/cancel step before anything is recorded.
- **24-hour customer service window** — business-initiated free-form messages are refused outside 24 hours since the customer's last inbound message (`CustomerServiceWindowClosed`); a pre-approved template payload is built instead. A webhook delivered more than 24 hours late also gets a template reply.
- **Human handoff** — on request, mid-flow, or after 3 unrecognized messages in a row; the bot then stays silent until `resume` or a 4-hour handoff expiry.
- **Idempotency** — duplicate webhook deliveries are detected by message id and produce no reply and no state change (webhooks are at-least-once). Delivery statuses are deduped the same way.
- **Session expiry** — idle flow state is dropped after 30 minutes; the customer is told the session expired and starts fresh.
- **Reply builder** (`wappagent/replies.py`) — text, template, interactive button (max 3, titles ≤ 20 chars), and list (max 10 rows) payloads, validated locally against documented API limits.
- **CLI simulator** (`python -m wappagent`) — scripted demo conversation, or `--interactive` to type customer messages yourself.

## Results

Measured by `python3 eval/run_eval.py` on the labelled set in `data/labelled_messages.json` (144 messages, 12 per intent, including deliberate collisions):

| Metric | wappagent | Naive keyword baseline |
|---|---|---|
| Intent accuracy | **0.931** (134/144) | 0.479 (69/144) |
| Intent macro-F1 | **0.933** | 0.540 |
| Flow completion (scripted cooperative conversations) | **36/36** (12 order, 12 appointment, 12 support) | n/a |
| Duplicate deliveries flagged, replies on redelivery | **4/4 flagged, 0 replies**, flow completed exactly once | n/a |

The baseline is a first-matching-keyword classifier with a fixed intent order — it fails exactly where order matters (it reads "cancel my appointment" as an appointment). Flow scenarios include spread-out answers, multi-slot first messages, and an invalid quantity corrected on re-prompt; they are cooperative scripts, so 36/36 shows the state machine completes its happy paths, not that real customers always finish.

## Failure modes (honest list)

The 10 intent errors on the labelled set, grouped:

- **No stemming or synonyms** — "Any offers today", "What is the closing time", "The app keeps crashing", "Undo my order", "Where is your office", "How do I get there", "I want to speak to someone" all fall to `unknown` because no rule phrase matches. The fallback menu (or handoff after 3 misses) is the safety net, not understanding.
- **Keyword collisions** — "There is an error at checkout" is read as `order` (checkout outscores error), "Connect me to the support team" as `support` instead of `human`, "That is all, thanks" as `thanks` instead of `goodbye`.
- **English-first** — a few Roman Urdu greetings/thanks are included; other languages are not handled.
- **Dates and times are shape-checked, not calendar-checked** — "tomorrow", weekdays, `YYYY-MM-DD`, and `3pm`/`15:00` shapes are accepted; "2026-13-40" would pass the regex and needs real validation before a production booking.
- **In-memory state** — sessions, dedupe ids, and completed records live in process memory. A restart loses them; the dedupe store is capped (default 10,000 ids) and an evicted id redelivered later would be processed again. Production needs a database.
- **Slot extraction is regex-based** — unusual phrasings fall back to asking the question again rather than extracting wrongly, which is safe but slower for the customer.

## Design decisions

- **Stdlib only, Python 3.12** — no dependencies, no network, runs anywhere; `unittest` for tests.
- **Rules over a model for intent** — deterministic, explainable per message (scores are returned), and testable in CI. The labelled set exists so a future ML classifier has to beat 0.931 accuracy / 0.933 macro-F1 to justify itself.
- **Extraction before re-asking, but never leak** — each turn first extracts every slot it can find, then fills only the slot that was awaited, so an extracted name cannot be mistaken for the next slot's answer.
- **Confirm before recording** — no flow completes without an explicit yes; `cancel` works at any point in a flow.
- **Fail locally on API limits** — invalid reply payloads raise `ValueError` at build time instead of failing at Meta.

## How to run

```bash
python3 -m wappagent                # scripted demo conversation
python3 -m wappagent --interactive  # type customer messages yourself
python3 -m unittest discover -s tests -v   # 53 tests
python3 eval/run_eval.py            # labelled evaluation + numbers above
```

## Layout

```
wappagent/   parser.py  intent.py  engine.py  replies.py  cli.py
data/        labelled_messages.json   (144 labelled inbound messages)
eval/        run_eval.py
tests/       test_parser.py  test_intent.py  test_replies.py  test_engine.py
```

## License

MIT — see [LICENSE](LICENSE).
