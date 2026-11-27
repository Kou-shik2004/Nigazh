#!lua flags=no-writes
-- The reserved part of a Show's seat map (3.2; low-level 9). Reads only: it never trims an ended
-- member, because the once-a-second sweep (3.2 (b)) must still find it to publish the Seat as
-- available.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] the Show's seat map version key,
-- KEYS[3] the Show's sold Seats.
-- Returns {the members whose end time is still ahead, as Seat index, end time in ms, Seat index, ...
-- in end-time order; the version, or nil when no flush has written it yet; the Seats sold since they
-- were reserved, which the 1 s booked copy may not hold yet}.
-- "Still ahead" is read against the store's own clock, the one the reserve script wrote the end times
-- with, so every app copy agrees; the bound is exclusive: a Reservation ends at its end time.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local reserved = redis.call('ZRANGE', KEYS[1], '(' .. now_ms, '+inf', 'BYSCORE', 'WITHSCORES')
return {reserved, redis.call('GET', KEYS[2]), redis.call('SMEMBERS', KEYS[3])}
