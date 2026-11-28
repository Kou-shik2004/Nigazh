#!lua
-- Whether an account with its own signed pass holds a place inside a Show (3.8, 3.11; low-level
-- 9). After a store restart the set is empty: a pass let in before the restart was found, and not
-- ended, is counted inside again.
-- KEYS[1] the inside sorted set, KEYS[2] the store's restart marker.
-- ARGV[1] the account ID, ARGV[2] the pass's let-in time (ms), ARGV[3] its end (ms).
-- Returns 1 if the account is inside.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local ends = redis.call('ZSCORE', KEYS[1], ARGV[1])
if ends then
  return tonumber(ends) > now_ms and 1 or 0
end
local restart = redis.call('GET', KEYS[2])
if not restart or tonumber(ARGV[2]) >= tonumber(restart) or tonumber(ARGV[3]) <= now_ms then
  return 0
end
redis.call('ZADD', KEYS[1], ARGV[3], ARGV[1])
-- A set made by this call gets a life of its own; the next let-in gives it the Show's.
redis.call('EXPIREAT', KEYS[1], math.floor(ARGV[3] / 1000) + 86400, 'NX')
return 1
