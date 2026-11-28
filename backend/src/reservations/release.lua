#!lua flags=allow-oom
-- Release a Buyer's Reservation (3.2; low-level 9): its Seats are free at once. One atomic step.
-- `allow-oom`: a plain `#!lua` script is refused whole on a store over its memory limit (tried on the
-- real server, 23 Nov), and a release is the one thing that should still work then: it gives back
-- far more memory than the few bytes it notes for the seat map and the grab-and-release count.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] the Buyer's Reservation hash,
-- KEYS[3] the Show's pending map of changed Seats, KEYS[4] the set of Shows with pending changes,
-- KEYS[5] the Show's sold Seats, KEYS[6] the Show's end times by account,
-- KEYS[7] the account's grab-and-release count for the Show (3.8, 12-08).
-- ARGV[1] the lock key prefix (`reservations:lock:<showId>:`), ARGV[2] the Show ID,
-- ARGV[3] the account ID, ARGV[4] the count's life in ms.
-- A Seat is freed only while its lock still holds this Reservation's ID: a lock that holds another
-- ID is another Buyer's now (this one ended and the Seat was taken), so it stays, with its member.
-- Returns {1, the Seat indexes as one text} when the Buyer had a Reservation (live, or ended and
-- still inside the lock grace), or {0} when there was nothing to release.
local id = redis.call('HGET', KEYS[2], 'id')
if not id then
  return {0}
end
local seats_text = redis.call('HGET', KEYS[2], 'seats')
local paid = false
for seat in string.gmatch(seats_text, '[^,]+') do
  if redis.call('SISMEMBER', KEYS[5], seat) == 1 then
    paid = true
  end
  local lock = ARGV[1] .. seat
  if redis.call('GET', lock) == id then
    redis.call('DEL', lock)
    redis.call('ZREM', KEYS[1], seat)
    -- A Seat the Buyer has paid for stays booked: it is never published as free.
    if redis.call('SISMEMBER', KEYS[5], seat) == 0 then
      redis.call('HSET', KEYS[3], seat, 'a')
      redis.call('SADD', KEYS[4], ARGV[2])
    end
  end
end
-- An end without a Booking counts once (3.8): the member is gone when the sweep or the count before
-- a reserve already counted this Reservation's run-out. Each count gives the count its full life
-- again, so the refusal after the cap lasts the whole time (3.8: "cannot reserve that show again for
-- 30 minutes"). The same steps are in sweep.lua, grab.lua and reserve.lua.
if redis.call('ZREM', KEYS[6], ARGV[3]) == 1 and not paid then
  redis.call('INCR', KEYS[7])
  redis.call('PEXPIRE', KEYS[7], ARGV[4])
end
redis.call('DEL', KEYS[2])
return {1, seats_text}
