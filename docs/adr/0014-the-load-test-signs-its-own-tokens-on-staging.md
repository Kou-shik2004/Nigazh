# The load test signs its own tokens on staging

Real sign-ins cannot drive a load test. Tens of thousands of test browsers would each renew a 60-second Clerk token,
hundreds of calls a second to Clerk: its limits refuse that, and the run would measure Clerk instead of this app.

So when `CONCERT_ACCOUNTS_LOAD_TEST_KEY` is set, a token that Clerk's check refuses is checked once more against that
key. The load test's token is held to the same claims: signature, expiry, issuer and allowed party. The account's role
and status still come from our database. Each accepted use writes a `load_test_key_used` warning. The production check
refuses to start when the key is set.

The key is a shared secret (HS256), because k6 signs HMAC with its built-in module at almost no CPU, and the load
generator shares its machine with the app. Only HS256 is accepted on this path and only RS256 on Clerk's, so a token of
one signer never passes as the other's.

Cost: whoever holds the key can act as any account on staging. Staging holds test data only and is reached through an
SSH tunnel.

Rejected: Clerk test users (the call rate above); an RSA key pair (each token signed through WebCrypto in k6, more
generator CPU for no gain on a machine that holds the key anyway).
