# Rotating the QR key

Each ticket's QR code holds `<key id>.<ticket id>.<signature>`: an HMAC-SHA256 of the ticket ID with a server key,
cut to 128 bits. The value is never stored. It is computed again each time a PDF is built (a download,
the ticket email, the date-change email), always with the signing key. The keys are one setting,
`CONCERT_BOOKINGS_QR_KEYS`, a JSON map of key ID to key. `CONCERT_BOOKINGS_QR_SIGNING_KEY_ID` names the one that signs.
Every key in the map still checks, so a rotation overlaps.

A PDF a Buyer already saved keeps the key ID it was made with. An old key is therefore needed until every Show that had
sold tickets at the switch has started. A Buyer who downloads the ticket again gets a value signed with the new key.

What the signature protects: nobody can make a valid QR value for a ticket without the key. No scanner checks it yet;
when one is added, it checks with the same map.

In production the setting is in the parameter store: change it with `compose/production/put-setting.sh`, and "deploy"
means running the `deploy` workflow ([production-secrets.md](production-secrets.md)).

## Rotate on a schedule

1. Make a new key: at least 32 random characters, `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Add it to the map under a new ID (letters, digits, `-` and `_`, up to 32), keeping the old one:
   `{"1":"<old key>","2":"<new key>"}`. Set the signing ID to `2`. Deploy, then restart the workers too (they build the
   email PDFs). Every new PDF is now signed with key 2, and values signed with key 1 still check.
3. Wait until the last Show that had sold tickets before step 2 has started (the Admin's Show list, by date).
4. Remove ID `1` from the map. Deploy.

The app refuses to start, naming the setting, when the map is empty, when the signing ID is not in the map, or when an ID
has a dot or is too long. In production it also refuses any key in the map that is under 32 characters or a placeholder.

## If a key may have leaked (logged, committed, seen by someone who left)

A leaked key lets anyone make a QR value for any ticket ID. Rotate at once:

1. Do steps 1 and 2 above, but in step 2 leave the leaked key out of the map: `{"2":"<new key>"}`.
2. Deploy. Every value signed with the leaked key now fails the check. Buyers get a valid one by downloading the ticket
   again from "My tickets". Until a scanner exists, nothing else depends on the old values.
3. Find how it leaked and fix that.
