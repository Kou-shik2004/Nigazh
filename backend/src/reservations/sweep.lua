#!lua flags=allow-oom
-- Free one Show's ended Reservations on the open seat maps (3.2 (b), low-level 9): their members
-- leave the reserved set and each Seat is written as `a` into the pending map, so the next flush
-- publishes it. One atomic step, so every app copy may run it: a second one finds nothing.
-- A sold Seat is not written: settle leaves its member to end by itself, and it stays booked.
-- The same step counts each ended Reservation that has no sold Seat in the account's
-- grab-and-release count (3.8, 12-08), once: its account leaves the end-times set here.
-- `allow-oom`: it gives memory back, and the maps must keep up on a full store.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] its pending map, KEYS[3] its sold Seats,
-- KEYS[4] the set of Shows with reserved Seats, KEYS[5] the set of Shows with pending changes,
-- KEYS[6] the Show's end times by account.
-- ARGV[1] the Show ID, ARGV[2] and ARGV[3] what comes before and after the account ID in a
-- Reservation hash's key, ARGV[4] and ARGV[5] the same for a grab-and-release count's key,
-- ARGV[6] the count's life in ms.
-- The hash and count keys are built here, as the lock keys are in the reserve script: this runs on
-- the one kept store of 3.11. Returns how many Reservations of Seats ended.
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

-- Each count gives the count its full life again, so the refusal after the cap lasts the whole time
-- (3.8: "cannot reserve that show again for 30 minutes"); the same steps are in release.lua, grab.lua
-- and reserve.lua. The hash is still there: it lives through the lock grace, and this runs every
-- second.
for _, account in ipairs(redis.call('ZRANGE', KEYS[6], '-inf', now_ms, 'BYSCORE')) do
  redis.call('ZREM', KEYS[6], account)
  local seats_text = redis.call('HGET', ARGV[2] .. account .. ARGV[3], 'seats')
  if seats_text then
    local paid = false
    for seat in string.gmatch(seats_text, '[^,]+') do
      if redis.call('SISMEMBER', KEYS[3], seat) == 1 then
        paid = true
      end
    end
    if not paid then
      local count = ARGV[4] .. account .. ARGV[5]
      redis.call('INCR', count)
      redis.call('PEXPIRE', count, ARGV[6])
    end
  end
end
return #ended
