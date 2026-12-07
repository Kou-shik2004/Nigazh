# Changing the Razorpay webhook secret

Razorpay signs every webhook event's raw body with one secret, the one typed into the endpoint in its dashboard (Account &
Settings, Webhooks, the endpoint, Secret). The app checks it against `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` and answers 400 to
anything else. The two can never be changed at the same moment, so during a change the app accepts two secrets: the new one,
and the old one in `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET` until the time in
`CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET_UNTIL`. Past that time the old one is refused with no redeploy.

Why 24 hours: Razorpay retries a failed delivery for 24 hours. Its docs do not say whether a retry after a change is signed with
the old secret or the new one; accepting both for that long covers both cases.

The secret is ours (Razorpay takes any text we type), so the app holds it to the rules of every secret we make: at least 32
characters and no placeholder, or it refuses to start in production.

## Change it on a schedule

1. Make a new secret: `openssl rand -hex 24` (48 characters).
2. In the settings (`.env` in development and staging; in production the parameter store, with `compose/production/put-setting.sh`), all three together:
   - `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET` = the value `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` has now;
   - `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET_UNTIL` = 25 hours from now, with its offset (`2026-11-28T10:30:00+05:30`):
     the 24 hours of Razorpay's retries start at step 4, and the hour is for doing it;
   - `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` = the new secret.
   Deploy (in production the `deploy` workflow; in development `docker compose up --detach api`). Every copy now
   accepts both.
3. Check the app took it: the API started (it refuses to start when only one of the two previous values is set, naming them).
4. In Razorpay's dashboard, in the same mode (Test or Live), edit the endpoint, paste the new secret in Secret, save.
5. Check: the next deliveries in the endpoint's log answer 200, and `concert_webhook_refused_total{provider="razorpay"}` stays flat.
6. After the end time: empty the two previous values and deploy. In production, delete their two parameters instead
   (`put-setting.sh` refuses an empty value):
   `aws ssm delete-parameters --region ap-southeast-2 --names /concert/production/app/CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET /concert/production/app/CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_PREVIOUS_SECRET_UNTIL`. (Nothing breaks if this waits: the old secret is already refused.)

## If the secret may have leaked (logged, committed, seen by someone who left)

Anyone with it can send events that pass the check. The harm is small (the settle task asks Razorpay itself and never trusts the event), but change it at once and give the leaked secret no overlap:

1. Make a new secret (step 1 above). Set only `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` to it; leave both previous values empty.
2. Deploy, then paste it into Razorpay's dashboard (step 4) straight away. Events Razorpay sends in between are refused and retried;
   any that end up refused for good are found by reconciliation within a minute or two, and can be replayed
   (`razorpay-webhook-replay.md`).
3. Find how it leaked and fix that.
