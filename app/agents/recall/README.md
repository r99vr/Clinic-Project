# Recall and treatment-plan follow-up agents

Both write to the patient first, offer up to 3 free times as buttons, and book on one
tap. The shared rules, message and buttons are in `app/agents/outreach.py`.

| | Recall (`recall/service.py`) | Plan follow-up (`plan_followup/service.py`) |
| --- | --- | --- |
| Runs | daily, `RECALL_HOUR` (9) | daily, `PLAN_FOLLOWUP_HOUR` (10) |
| Who | `patients.next_recall_date` has come, nothing booked | active plan whose next step isn't booked |
| Repeats | after 14 days, 2 messages at most | after 7 days, 3 messages per step at most |
| "Not now" | quiet for 30 days | quiet for 14 days |
| Callback prefix | `rc:` | `pf:` |

- A patient never gets two of these messages within 3 days, from either agent.
- No Telegram, or no booking after the last message: `*_needs_call` tells staff to phone.
- The message is saved in the chat history, so a typed answer goes to the reception agent
  with its context. A chat booking for that service within 7 days gets the agent's
  `appointments.source`, which is what the dashboard counts as recovered money.
- Plan steps are ticked off from completed visits: right away on `visit_completed`, and
  again in the daily run. When all are done the plan becomes `completed`.
- Events: `<agent>_sent`, `_failed`, `_needs_call`, `_snoozed`; `plan_step_done`,
  `plan_completed`; and `appointment_booked` from a button.

The model writes only the greeting; service and times are added by code. If its text has
digits, misses the patient's name or is late, a fixed sentence is used.
All limits are guesses, marked `[GUESS]` in the code.
