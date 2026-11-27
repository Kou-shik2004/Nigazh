# Live streams are fed by a pending map and one subscriber per app copy

A browser watches a Show over server-sent events. A change to a Seat is written into the Show's pending map in the same
atomic store step as the change. Every app copy flushes that map twice a second with one script, which raises the map's
version and publishes one message; a second copy at the same moment finds nothing, so no copy is the leader. Each copy
keeps one pub/sub connection and passes each message to its own viewers.

Pub/sub delivers at most once, so the push is only a hint: the browser reads the whole map after every connect, and a
copy sends `resync` whenever it may have missed a message (a new subscription after a failure, a browser too slow for
its queue). A stream sends its first event only after its channel is subscribed.

The stream is signed in by Clerk's `__session` cookie, because `EventSource` can send no header. The page must be ours:
its `Origin` is an allowed one, or it sends no `Origin` and `Sec-Fetch-Site: same-origin`, which is what a browser does
for a request to its own site.

Rejected: WebSockets (nothing flows from the browser); a replay of recent messages for a reconnect (a full read is
already needed and is simpler); one publish per change (about 120,000 messages a second at the design's sale size,
against about 5,000 grouped).
