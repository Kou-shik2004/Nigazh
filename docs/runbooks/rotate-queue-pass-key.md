# Rotating the queue pass key

A Buyer who is let in to a queued Show gets a pass: an HMAC-signed value for one account and one Show, sent with the
reserve request. The keys are one setting, `CONCERT_QUEUE_PASS_KEYS`, a JSON map of key ID to key.
`CONCERT_QUEUE_PASS_SIGNING_KEY_ID` names the one that signs. Every key in the map still checks, so a rotation overlaps.
A pass lives 5 minutes (`CONCERT_QUEUE_PASS_LIFE_SECONDS`), so an old key is needed for 5 minutes only.

What the signature protects: nobody can skip the queue of a queued Show without a key.

In production the setting is in the parameter store: change it with `compose/production/put-setting.sh`, and "deploy"
means running the `deploy` workflow ([production-secrets.md](production-secrets.md)).

## Rotate on a schedule

1. Make a new key: at least 32 random characters, `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Add it to the map under a new ID (letters, digits, `-` and `_`, up to 32), keeping the old one:
   `{"1":"<old key>","2":"<new key>"}`. Set the signing ID to `2`. Deploy: every copy now signs with key 2 and still
   checks key 1.
3. Wait 5 minutes (the pass life) after the last copy switched. Every pass signed with key 1 has then ended.
4. Remove ID `1` from the map. Deploy.

The app refuses to start, naming the setting, when the map is empty, when the signing ID is not in the map, or when an
ID has a dot or is too long. In production it also refuses any key in the map that is under 32 characters or a
placeholder.

## If a key may have leaked (logged, committed, seen by someone who left)

A leaked key lets anyone make a pass for any account and Show, so they skip the queue. Rotate at once:

1. Do steps 1 and 2 above, but in step 2 leave the leaked key out of the map: `{"2":"<new key>"}`.
2. Deploy. Every pass signed with the leaked key now fails the check. A Buyer who was inside gets 403
   `QUEUE_PASS_REQUIRED` and joins the queue again.
3. Find how it leaked and fix that.
