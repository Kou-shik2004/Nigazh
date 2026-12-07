# Rotating the device cookie key

The `__Host-device` cookie is signed. Its keys are one setting,
`CONCERT_ACCOUNTS_DEVICE_COOKIE_KEYS`, a JSON map of key ID to key, and `CONCERT_ACCOUNTS_DEVICE_COOKIE_SIGNING_KEY_ID` names the
one that signs. Every key in the map still verifies, so a rotation overlaps and nobody is signed out of their device ID.
A cookie lives 30 days (`CONCERT_ACCOUNTS_DEVICE_COOKIE_LIFE_SECONDS`), so an old key is needed for 30 days only.

What a device cookie protects is the device limit and the no-cookie budget (the per-address limit for requests without a valid cookie). Losing it costs nothing else: a browser with
no valid cookie gets a new one on its next request.

In production the setting is in the parameter store: change it with `compose/production/put-setting.sh`, and "deploy"
means running the `deploy` workflow ([production-secrets.md](production-secrets.md)).

## Rotate on a schedule

1. Make a new key: at least 32 random characters, from a password generator or `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
2. Add it to the map under a new ID (letters, digits, `-` and `_`, up to 32), keeping the old one:
   `{"1":"<old key>","2":"<new key>"}`. Set the signing ID to `2`. Deploy: every copy now signs with key 2 and still reads key 1.
3. Wait 30 days (the cookie life). Every cookie signed with key 1 has then expired and was replaced.
4. Remove ID `1` from the map. Deploy.

The app refuses to start, naming the setting, when the signing ID is not in the map, when an ID has a dot or is too long, and in
production when any key in the map is under 32 characters or a placeholder.

## If a key may have leaked (logged, committed, seen by someone who left)

A forged cookie lets one client choose its own device ID, which gives it a fresh device budget. Rotate at once, and do not wait:

1. Do steps 1 and 2 above, but in step 2 leave the leaked key out of the map: `{"2":"<new key>"}`.
2. Deploy. Every cookie signed with the leaked key now reads as none: its browser gets a new cookie on its next request. The cost
   is that every browser gets a new device ID once, and the no-cookie budget (30 a minute per IP) is used by those first
   requests, so a shared address may see a few 429s for a minute.
3. Find how it leaked and fix that.
