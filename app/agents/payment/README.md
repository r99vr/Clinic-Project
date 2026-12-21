# Payment agent (fake payments)

No payment gateway and no real money: the button in Telegram marks the invoice paid.

1. Staff press «انتهت الزيارة» on an appointment in the dashboard
   (`POST /api/dashboard/appointments/{id}/complete`, `app/services/visits.py`), which writes `visit_completed`.
2. The agent creates the invoice (the service's price) and sends it with a pay button (`py:<invoice_id>`).
3. The patient taps it: the invoice becomes `paid` and `invoice_paid` is written, which starts the reviews agent.
   Or staff press «دفع في العيادة» in the same appointment details (`POST .../pay`), with the same effect.
4. Still unpaid after 24 hours: one reminder. The model writes only its opening line. Money paid after a
   reminder shows up in the dashboard's recovered total. "Simulate day" sends the reminder without the 24-hour wait.

Events are listed at the top of `service.py`. Patients without Telegram get an invoice but no message, so staff record their payment.
