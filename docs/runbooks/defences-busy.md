# Defences busy

Warning. In the last 5 minutes the rate limits refused ten times more requests a second than in the 6 hours before, and more than one a minute (`concert_ratelimit_refused_total`).
A quiet system going from 0 to 2 refusals does not fire it.

## What Buyers notice

Most Buyers notice nothing: the limits refuse a client that sends too many requests. A shared address (an office, a mobile network) can see its own Buyers refused with 429 `RATE_LIMITED`.

## Check first

1. **Who is refused.** In Grafana Explore on Prometheus: `sum by (group, key_kind) (rate(concert_ratelimit_refused_total[5m]))`.
   `ip` or `no_cookie` (group `all`): one address, or many Buyers behind one. `account` or `device` with a group (`reserve`, `seat_map`...): one signed-in account or device hammering a route.
   `global` (reserve): all Buyers together passed the cap on a route bots abuse.
2. **Is the service hurt.** The Overview: request rate, "Many errors", latency. A refusal is cheap; the limits doing their job is the good case.
3. **Who it is.** IP-limit refusals write no log line (a flood must not fill the logs). The edge's access log has the address: `docker compose logs edge | tail`; in production CloudFront's logs.
   Account and device refusals are warnings with the request ID in Loki.

## Recover

- A real sale peak or one busy office: nothing to do; if Buyers complain, raise that group's limit in the settings (`CONCERT_CORE_*_LIMIT_PER_MINUTE`) and redeploy.
- One address or account that is abusing: block it at the edge (CloudFront or the host's firewall); an account can be suspended by an Admin.
- If the kept store is down the limits are not applied at all (they fail open): fix "Store down" first.
- Note the new normal. The alert compares with the last 6 hours, so a long attack becomes normal after 6 hours: read the panel, not only the alert.
