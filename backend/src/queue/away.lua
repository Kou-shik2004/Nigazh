#!lua
-- Mark one waiting account as away, by the store's own clock (3.8; low-level 9).
-- KEYS[1] the Show's waiting sorted set, KEYS[2] its away sorted set. ARGV[1] the account ID.
-- Only an account that is waiting can be away. The away set ends when the waiting set does.
if not redis.call('ZSCORE', KEYS[1], ARGV[1]) then
  return 0
end
local time = redis.call('TIME')
redis.call('ZADD', KEYS[2], time[1] * 1000 + math.floor(time[2] / 1000), ARGV[1])
redis.call('EXPIREAT', KEYS[2], redis.call('EXPIRETIME', KEYS[1]))
return 1
