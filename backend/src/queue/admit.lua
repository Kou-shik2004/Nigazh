#!lua
-- Count accounts with an open seat map inside, when the Admin turns the queue on (3.10; low-level
-- 9). One atomic step on the store's own clock.
-- KEYS[1] the Show's inside sorted set, KEYS[2] its waiting sorted set (an admitted account leaves it). ARGV[1] the pass life in ms, ARGV[2] when the Show's queue
-- keys expire (unix seconds), ARGV[3..] the account IDs.
-- Returns {now in ms, then each account's end inside, in order}: an account already inside (a
-- Reservation holder, or one admitted by another copy) keeps its end.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local reply = {now_ms}
for i = 3, #ARGV do
  redis.call('ZADD', KEYS[1], 'NX', now_ms + tonumber(ARGV[1]), ARGV[i])
  redis.call('ZREM', KEYS[2], ARGV[i])
  local ends = tonumber(redis.call('ZSCORE', KEYS[1], ARGV[i]))
  if ends <= now_ms then
    ends = now_ms + tonumber(ARGV[1])
    redis.call('ZADD', KEYS[1], ends, ARGV[i])
  end
  reply[#reply + 1] = ends
end
redis.call('EXPIREAT', KEYS[1], ARGV[2])
return reply
