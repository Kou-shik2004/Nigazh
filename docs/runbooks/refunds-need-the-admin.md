# Refunds need the Admin

Warning. At least one refund is on the Admin's list (`GET /api/v1/admin/failed-refunds`): Razorpay refused it after the app's three
retries, 1 hour, 6 hours and 24 hours after each refusal, or Razorpay has held it as pending for 14 days
(`CONCERT_PAYMENTS_REFUND_STUCK_DAYS`; Razorpay's normal time is 5 to 7 working days). The scheduler reads both from the `payment` table
every 30 s as `concert_refunds_need_admin{problem="refused"}` and `{problem="pending_at_gateway"}`. The alert stays on until the list is
empty.

Commands below use `dc` from [production-data.md](production-data.md).

## What Buyers notice

A Buyer whose refund was refused got one email, "Your refund of ... is delayed", which says our team has it and will send it by hand. A Buyer whose refund is stuck at Razorpay notices nothing from us: their bank has not shown the money after two weeks. Nobody
else is affected; booking and payments work as usual.

## Check first

1. The list: as the Admin, `GET /api/v1/admin/failed-refunds`: each item names the payment, the Booking, the Show, the amount, the
   `problem` (`refused` or `pending_at_gateway`), the `refusals` and, for a stuck one, Razorpay's refund ID.
2. Why Razorpay refused: `dc logs --tail 500 worker | grep refund_refused`. Each line carries the payment, the count and,
   for a refusal at the create, `razorpay_code` and `razorpay_reason`. A refusal by `refund.failed` names Razorpay's refund
   (`razorpay_refund_id`); its reason is on that refund in Razorpay's dashboard ("Transactions", "Refunds").
3. Many at once: many refused refunds in a short time point at our Razorpay account, not the Buyers' banks: read the reasons in step
   2 and the account's state in Razorpay's dashboard before retrying any.
4. A stuck one: look up its refund ID in Razorpay's dashboard. The refund finder (`payments.find_cancel_refunds`)
   asks Razorpay about it once a day and applies what it says, so "processed" there and still on our list means the
   finder is not running: check [Background work late](background-work-late.md) first.

## Recover

- A refused refund, once the cause is fixed: `POST /api/v1/admin/payments/{paymentId}/refund-retries` as the
  Admin. It answers 202, takes the refund off the list and queues it; the action is in `GET /api/v1/admin/actions`. If Razorpay refuses
  it again, it comes straight back to the list (no second email to the Buyer).
- A refund Razorpay cannot make at all (the Buyer's card or account closed): pay the Buyer back outside the app, through Razorpay
  support or a bank transfer, and keep the record. The row stays on the list; this app has no "paid by hand" state yet.
- A stuck refund: raise it with Razorpay support with its refund ID. When Razorpay finishes it, its `refund.processed` event (or the finder's
  next daily check) marks the Booking refunded, sends the refund email and takes it off the list.
