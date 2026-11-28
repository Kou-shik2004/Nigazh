#!lua
-- Let Buyers in from the front of one Show's queue, up to the free space (3.8; low-level 9). One
-- atomic step on the store's own clock, so every app copy and worker may run it at once and never
-- let in more than the space.
-- KEYS[1] the waiting sorted set (member account, score its place), KEYS[2] the inside sorted set
-- (score pass end, ms), KEYS[3] the away sorted set (score drop time, ms), KEYS[4] the paused
-- string, KEYS[5] the set of Shows with Buyers waiting.
-- ARGV[1] the Show ID, ARGV[2] the space inside, ARGV[3] the pass life in ms, ARGV[4] the away
-- grace in ms, ARGV[5] and ARGV[6] what comes before and after an account ID in its Reservation
-- hash key. Those keys are built here, not passed in KEYS: the one kept store of 3.11.
-- ARGV[7] '0' before the Show's booking opens: nobody is let in yet, so the countdown's joiners get
-- their random places at the opening (3.8).
-- Returns {now in ms, accounts let in, accounts dropped, how many wait, how many are inside}.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local now_us = time[1] * 1000000 + time[2]
-- Both sets end when the Show's queue keys do.
local expires = redis.call('EXPIRETIME', KEYS[1])
if expires < 0 then
  expires = redis.call('EXPIRETIME', KEYS[2])
end

-- Ended passes. A Reservation that still runs keeps its Buyer inside until its own end. One that
-- ended without a Booking (its hash is still there, in the lock grace) sends them to the back: one
-- go per turn. A pass with no Reservation, or one released, just ends.
for _, account in ipairs(redis.call('ZRANGE', KEYS[2], '-inf', now_ms, 'BYSCORE')) do
  local ends = redis.call('HGET', ARGV[5] .. account .. ARGV[6], 'ends_ms')
  if ends and tonumber(ends) > now_ms then
    redis.call('ZADD', KEYS[2], ends, account)
  else
    redis.call('ZREM', KEYS[2], account)
    if ends then
      redis.call('ZADD', KEYS[1], 'NX', now_us, account)
    end
  end
end

local admitted, dropped = {}, {}
if redis.call('EXISTS', KEYS[4]) == 0 then
  -- An away Buyer whose grace is over loses the place.
  local cutoff = now_ms - tonumber(ARGV[4])
  for _, account in ipairs(redis.call('ZRANGE', KEYS[3], '-inf', cutoff, 'BYSCORE')) do
    redis.call('ZREM', KEYS[3], account)
    if redis.call('ZREM', KEYS[1], account) == 1 then
      dropped[#dropped + 1] = account
    end
  end
  local free = tonumber(ARGV[2]) - redis.call('ZCARD', KEYS[2])
  if ARGV[7] == '1' and free > 0 then
    -- An away Buyer inside the grace keeps its turn: it uses one free place and the rest go on.
    for _, account in ipairs(redis.call('ZRANGE', KEYS[1], 0, free - 1)) do
      if not redis.call('ZSCORE', KEYS[3], account) then
        redis.call('ZREM', KEYS[1], account)
        -- NX: an account already inside keeps the pass it has.
        if redis.call('ZADD', KEYS[2], 'NX', now_ms + tonumber(ARGV[3]), account) == 1 then
          admitted[#admitted + 1] = account
        end
      end
    end
  end
end

if expires > 0 then
  redis.call('EXPIREAT', KEYS[1], expires)
  redis.call('EXPIREAT', KEYS[2], expires)
end
local waiting = redis.call('ZCARD', KEYS[1])
-- A paused Show stays listed, so the run still reads it and can resume it.
if waiting == 0 and redis.call('EXISTS', KEYS[4]) == 0 then
  redis.call('SREM', KEYS[5], ARGV[1])
elseif waiting > 0 then
  -- A Buyer sent to the back may be the only one waiting, in a Show no longer listed.
  redis.call('SADD', KEYS[5], ARGV[1])
end
return {now_ms, admitted, dropped, waiting, redis.call('ZCARD', KEYS[2])}
