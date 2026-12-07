# Pay with Razorpay's test mode

Payments run on [Razorpay](https://razorpay.com) with manual capture: the money is captured only after the Seats are
booked. Test mode works without KYC, and no real money moves.

## Keys

1. Sign up at Razorpay and switch the dashboard to **Test Mode**.
2. Open **Account & Settings**, then **API Keys**, and generate a key.
3. Put both values into the ignored `.env`, then run `task up` again:

   | `.env` name | Value |
   |---|---|
   | `CONCERT_PAYMENTS_RAZORPAY_KEY_ID` | Key ID (starts with `rzp_test_`). Public: Checkout needs it |
   | `CONCERT_PAYMENTS_RAZORPAY_KEY_SECRET` | Key Secret. Backend only |

That is enough to pay. In Checkout choose **Netbanking**, pick any bank and press **Success** on the test bank's page.
The page reports Checkout's result to the API, which settles the payment, and the reconciliation job asks Razorpay
about any payment that has not settled.

## Webhook (optional)

Razorpay's webhook is a second way for the API to hear about a payment. Razorpay sends webhooks only to a public HTTPS
address (it refuses `localhost` and `ngrok.io`), so the local API gets one from [zrok](https://zrok.io)'s free hosted
service.

1. In `.env`, set `ZROK2_ENABLE_TOKEN` (myzrok.io, the API console, "get started") and `ZROK2_SHARE_NAME` (a name you
   pick, in lowercase letters and digits). The name is reserved once, so the address never changes.
2. Set `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` to text you choose: `openssl rand -hex 24`.
3. Start the tunnel after `task up`:

   ```sh
   task tunnel   # shares the API at https://<ZROK2_SHARE_NAME>.<zrok's domain>
   ```

4. In the Razorpay dashboard (Test Mode), open **Account & Settings**, then **Webhooks**, then **Add New Webhook**:

   | Field | Value |
   |---|---|
   | URL | `https://<tunnel host>/api/webhooks/payment-gateway` |
   | Secret | The value of `CONCERT_PAYMENTS_RAZORPAY_WEBHOOK_SECRET` |
   | Events | `payment.authorized`, `payment.captured` and `payment.failed` only |

If the API answers 400 `HOST_NOT_ALLOWED` through the tunnel, add the tunnel's host to `CONCERT_CORE_ALLOWED_HOSTS`.

The tests never need the tunnel: they sign their own events with a test secret. Razorpay retries a failed delivery for
24 hours.

## Related

- [razorpay-webhook-replay.md](razorpay-webhook-replay.md): replay an event Razorpay could not deliver.
- [rotate-razorpay-webhook-secret.md](rotate-razorpay-webhook-secret.md): change the webhook secret.
