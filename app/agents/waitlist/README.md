# Waitlist and reviews agents

Both are workers: `app/workers/runner.py` polls the `events` table and calls them.
Wiring is in `app/workers/agents.py`; Telegram buttons and typed answers are in
`app/bot/worker_handlers.py` (included before the reception router).

## Waitlist (`app/agents/waitlist/`)
- Listens to `appointment_cancelled` and `appointment_rescheduled` (`payload.old`).
- Offers the freed slot to the first 3 matching waiting entries (same service fits the
  slot length, doctor allowed, preferred day/period, has Telegram, not the canceller).
- First «أبيه» books it (`source='waitlist'`); the others' messages change to "انحجز".
- Nobody answers in 15 min, or everyone declines: the next 3 are asked.
- A typed "أبيه" / "لا" works too (keywords first, then the model).
- Events (agent=`waitlist`, appointment_id = the cancelled appointment):
  `waitlist_offer_sent`, `waitlist_offer_declined`, `waitlist_offer_expired`,
  `waitlist_slot_filled`, `waitlist_slot_unfilled` (payload.reason).

## Reviews (`app/agents/reviews/`)
- Listens to `invoice_paid` (appointment_id set). The payment agent should write it.
- Sends 1–5 star buttons. 4–5: Google link (`GOOGLE_REVIEW_URL`). 1–3: asks for a
  comment, the model sorts it (wait_time, pain, staff, price, cleanliness, booking,
  result, other) and it goes privately to `MANAGER_TELEGRAM_CHAT_ID`. No comment within
  20 min: the manager gets the rating alone.
- Events (agent=`reviews`): `review_requested`, `review_received`,
  `review_google_link_sent`, `review_manager_alerted`, `review_skipped`.

The model only writes the offer's first line and reads text; every call has an
8 s timeout and a fixed fallback.
