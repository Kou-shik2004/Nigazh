#!lua flags=allow-oom
-- Free one Show's ended Reservations on the open seat maps (3.2 (b), low-level 9): their members
-- leave the reserved set and each Seat is written as `a` into the pending map, so the next flush
-- publishes it. One atomic step, so every app copy may run it: a second one finds nothing.
-- A sold Seat is not written: settle leaves its member to end by itself, and it stays booked.
-- `allow-oom`: it gives memory back, and the maps must keep up on a full store.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] its pending map, KEYS[3] its sold Seats,
-- KEYS[4] the set of Shows with reserved Seats, KEYS[5] the set of Shows with pending changes.
-- ARGV[1] the Show ID. Returns how many Reservations of Seats ended.
-- Ended is read against the store's own clock, with the same bound as the seat map read: a
-- Reservation ends at its end time.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local ended = redis.call('ZRANGE', KEYS[1], '-inf', now_ms, 'BYSCORE')
for _, seat in ipairs(ended) do
  if redis.call('SISMEMBER', KEYS[3], seat) == 0 then
    redis.call('HSET', KEYS[2], seat, 'a')
    redis.call('SADD', KEYS[5], ARGV[1])
  end
  redis.call('ZREM', KEYS[1], seat)
end
if redis.call('ZCARD', KEYS[1]) == 0 then
  redis.call('SREM', KEYS[4], ARGV[1])
end
return #ended
