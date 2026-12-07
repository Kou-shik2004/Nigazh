# Demo data and demo logins

The seed command adds made-up Organizers and Shows (the largest at 15,000 Seats, behind the virtual queue) and makes the demo Organizer an
approved one with two Shows. Each Show that has no Poster gets one from
`backend/src/seed_posters/`. It is run by hand, never by itself. It writes through the app's own rules, finds what is already there by name,
and prints what it would do until it gets `--execute`.

## Before the first run

1. The Admin exists ([admin-account.md](admin-account.md)): the command approves the made-up Organizers as the Admin.
2. Make the two demo accounts in Clerk, each with its own burner Gmail, verified: one Buyer, one that will be the Organizer. Sign in to the
   app once with each, so their `account` rows exist.
3. In the production Clerk instance, turn Device Trust off; leave the lockout and the breached-password check on.

## Giving the logins to visitors

The two logins are written at the top of the repository's `README.md`, not on the sign-in page. They are public:
use these two accounts for nothing else.

## Running it

```bash
# Look first: nothing is written.
task seed -- --demo-buyer-email <buyer> --demo-organizer-email <organizer>
# Write.
task seed -- --demo-buyer-email <buyer> --demo-organizer-email <organizer> --execute
```

In production, run it from the live release's image in a shell on the server ([production-data.md](production-data.md)):
`dc run --rm --no-deps api python -m src.seed` with the same arguments.

A second run prints "Nothing to change." The command exits 1 with its reason when the Admin or a demo account is missing, or when the demo
Buyer is not a Buyer. If it stops halfway, run it again: what was made is kept.

The Shows are dated 30 to 120 days after the run that made them. A Show is found by its Organizer and name, so past Shows are not made again
with new dates; add new ones to the list in `backend/src/seed.py`. A demo Show that someone renamed (the demo Organizer login is shared) is
made again under its old name: read the dry run first.

## When the demo Buyer is full

The demo Buyer is one shared login, and each Show lets one Buyer book at most 4 Seats. Every night at 02:00 IST a scheduled task cancels all
its Bookings (the parameter `/concert/production/app/CONCERT_BOOKINGS_DEMO_BUYER_EMAIL` names it; its log line is `demo_buyer_freed`). To give it
room during the day, cancel its Bookings on the demo Shows by the Buyer's own cancel (a refund starts for each one before its refund deadline, and the refund email goes to the demo address, which has no inbox):

```bash
task seed -- --demo-buyer-email <buyer> --demo-organizer-email <organizer> --free-demo-buyer
task seed -- --demo-buyer-email <buyer> --demo-organizer-email <organizer> --free-demo-buyer --execute
```

A Booking paid a few minutes ago may be refused with "Your payment is still being completed": run it again a little later.
