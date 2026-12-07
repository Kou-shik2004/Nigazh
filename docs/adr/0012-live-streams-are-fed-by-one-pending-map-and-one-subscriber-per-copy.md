# Live streams are fed by a pending map and one subscriber per app copy

Status: accepted on 28 Nov 2026.

## Context

A browser watches a Show's seat map over server-sent events. Several app copies serve these streams, and during a
rush many Seats change every second. Sending one message per change would cost about 120,000 messages a second at the
design's sale size; grouped, it is about 5,000.

## Decision

- A change to a Seat is written into the Show's pending map in the same atomic store step as the change.
- Every app copy flushes that map twice a second with one script, which raises the map's version and publishes one
  message. A second copy at the same moment finds nothing to flush, so no copy has to be the leader.
- Each copy keeps one pub/sub connection and passes each message to its own viewers.
- Pub/sub delivers at most once, so a message is only a hint. The browser reads the whole map after every connect, and
  a copy sends `resync` whenever it may have missed a message: a new subscription after a failure, or a browser too
  slow for its queue. A stream sends its first event only after its channel is subscribed.
- The stream is signed in by Clerk's `__session` cookie, because `EventSource` can send no header. Its `Origin` must
  be an allowed one, or it must send no `Origin` and `Sec-Fetch-Site: same-origin`, which is what a browser sends to
  its own site.

The flush is in [`backend/src/reservations/`](../../backend/src/reservations/) (`flush.lua`).

## Options considered

- WebSockets: nothing flows from the browser, so a two-way channel adds nothing.
- A replay of recent messages for a reconnect: the full read is needed anyway and is simpler.
- One publish per change: about 24 times the messages.

## Consequences

A viewer sees a change up to half a second late, plus the network. A missed message costs a full read of the map, not
a wrong map. The `Origin` check makes the stream refuse a page from another site.
