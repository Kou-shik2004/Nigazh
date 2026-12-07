# Money and tickets disagree

Warning. The daily money check (the task `payments.check_money`, 03:00 IST) found rows that break a rule no database
constraint can hold, or it has not run for two days. It only reads. Nothing is repaired by itself, because a wrong
automatic fix to money is worse than a late one.

The three checks, the label `check` on `concert_integrity_broken`:

| Check | The rule |
|---|---|
| `payment_booking` | Every `paid`, `refund_pending` or `refunded` payment has exactly one Booking, and no other payment has one |
| `seat_ticket` | Every `booked` Seat has one Ticket, every Ticket's Seat is `booked`, and a Booking's Tickets are its payment's Seats |
| `payment_total` | Every payment's amount is the sum of its Seats' ticket price, fee and GST on the fee |

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

Usually nothing yet. Depending on the row: a Buyer who paid has no Tickets, a Seat cannot be bought though nobody holds it, a Ticket shows a
Seat that can be sold again, or the amount on a Booking differs from what was charged.

## Check first

1. Did it run? If the count is not above zero, the alert is for two days without a run:
   `dc logs --tail 500 scheduler worker | grep check_money`, then [Background work late](background-work-late.md).
   After seven days without a run the alert goes quiet by itself (its query looks back seven days), so do not read
   silence as a fix.
2. Which rows: `dc logs worker | grep integrity_broken`. Each line has the `check` and the IDs (`payment_id`,
   `booking_id`, `show_seat_id`). At most 100 lines per check are written; the queries below list every row.
3. Many rows at once point at a bug in a release or a hand-run SQL statement, not at one sale: find what changed
   before fixing rows.
4. Look at a row as the read-only user ([production-data.md](production-data.md)), with the ID from the log:

```sql
-- payment_booking, payment_total: the payment, its Seats with their stored parts, its Booking.
SELECT * FROM payment WHERE id = '<payment_id>';
SELECT * FROM payment_seat WHERE payment_id = '<payment_id>';
SELECT * FROM booking WHERE payment_id = '<payment_id>';

-- seat_ticket: the Seat, its Ticket and every payment that names it.
SELECT * FROM show_seat WHERE id = '<show_seat_id>';
SELECT * FROM ticket WHERE show_seat_id = '<show_seat_id>';
SELECT p.* FROM payment_seat ps JOIN payment p ON p.id = ps.payment_id WHERE ps.show_seat_id = '<show_seat_id>';
```

5. What really happened to the money: look up the payment's `gateway_payment_id` in Razorpay's dashboard before changing anything.
   Razorpay is the truth about money taken and returned.

## Recover

Fix by hand as the migration user, in one transaction
([production-data.md](production-data.md#change-rows-when-a-runbook-asks-for-it)), and write down what you changed and
why in the [incident log](incident-log.md). Then run the check again and see the count return to zero:

```bash
dc exec worker python -c "from src.core import celery_app, config; \
celery_app.build_sender(config.load_settings().core).send_task('payments.check_money')"
```

- Money taken, no Booking (`payment_booking`, a `paid` payment): if the Seats are still free, there is no safe SQL shortcut to a
  Booking with its code, Tickets and email. Refund the Buyer in Razorpay's dashboard and mark the payment `failed` once Razorpay shows
  the refund.
- A Booking whose payment was never paid: if Razorpay shows no captured money, the Booking should not exist. Changing its status is not
  enough (the checks read every Booking), so free its Seats and remove it with the SQL below.
- A booked Seat with no Ticket (`seat_ticket`): if a paid payment names the Seat and it has a Booking, add the missing Ticket row. If no
  payment names it, set the Seat `available`.
- A Ticket whose Seat is not booked: if the Booking is real, set the Seat `booked`.
- A Ticket for another Seat than the payment's: correct the Ticket's `show_seat_id` to the paid Seat, then check both Seats' status.
  Tell the Buyer: their emailed QR code is for the Ticket, and its Seat has changed.
- A total that is not its parts (`payment_total`): compare the amount Razorpay charged with both. Correct whichever of `payment.amount`
  or the `payment_seat` parts is wrong. If the Buyer was charged too much, refund the difference in Razorpay's dashboard.

<!-- never-paid -->
A Booking whose payment was never paid, once Razorpay shows no money was taken. Tell the Buyer if they had an email with Tickets.

```sql
BEGIN;
UPDATE show_seat SET status = 'available' WHERE id IN (SELECT show_seat_id FROM ticket WHERE booking_id = '<booking_id>');
DELETE FROM ticket WHERE booking_id = '<booking_id>';
DELETE FROM email WHERE booking_id = '<booking_id>';
DELETE FROM booking WHERE id = '<booking_id>';
COMMIT;
```
