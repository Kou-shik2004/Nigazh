# Set up a Clerk instance for Nigazh

Sign-in, sign-up, Google sign-in and email verification run on [Clerk](https://clerk.com). The API checks Clerk's
session token with Clerk's public key, so it makes no call to Clerk per request. It keeps its own `account` table for
roles and suspension, read on every request, and creates the row on the first sign-in.

For a local run you only need the four keys in the README's
[Run it with Docker](../../README.md#run-it-with-docker). This page is the full setup that staging and production use.

## Dashboard settings

| Where | Setting |
|---|---|
| User & authentication | Email address with password, and Google; email verified at sign-up; account linking on |
| Attack protection | Breached-password check on; lockout after failed tries on; Device Trust (new-device codes) off |
| Account portal, user profile | **Delete account** on |
| Domains, allowed origins, redirect URLs | Only the site's own domains, and `http://localhost:5173` for a local run |
| Webhooks, **Add Endpoint** | URL `https://<public host>/api/webhooks/auth-provider`; events `user.created`, `user.updated` and `user.deleted` only |

A local run needs no webhook: the tests and the app sign their own events. To receive Clerk's real events locally, the
API needs a public URL, such as the tunnel in [razorpay-test-mode.md](razorpay-test-mode.md).

## Keys

The keys go only into the ignored `.env`. `.env.example` names each one.

| `.env` name | Where in the Clerk dashboard | Who reads it |
|---|---|---|
| `CLERK_PUBLISHABLE_KEY` | API keys, Publishable key | The sign-in page (public) |
| `CONCERT_ACCOUNTS_CLERK_SECRET_KEY` | API keys, Secret key | Backend only |
| `CONCERT_ACCOUNTS_CLERK_JWT_KEY` | API keys, JWKS Public Key (PEM), on one line | Backend |
| `CONCERT_ACCOUNTS_CLERK_ISSUER` | API keys, Frontend API URL (every token's `iss`) | Backend |
| `CONCERT_ACCOUNTS_CLERK_WEBHOOK_SECRET` | Webhooks, the endpoint, Signing Secret (`whsec_...`) | Backend only |
| `CONCERT_ACCOUNTS_AUTHORIZED_PARTIES` | The site's origins that tokens may be made for, as a JSON list | Backend |

## The Admin

The Admin account is made in the Clerk dashboard and given its role with `task admin -- <clerk_user_id> --execute`.
Its password rule is in [admin-account.md](admin-account.md).

## Related

- [clerk-webhook-replay.md](clerk-webhook-replay.md): replay an event Clerk could not deliver.
- [demo-data.md](demo-data.md): the demo accounts and the made-up Shows.
