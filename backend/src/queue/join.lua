#!lua
-- Add one account to a Show's queue (3.8; low-level 9). One atomic step, so two tabs joining at
-- once get one place.
-- KEYS[1] the Show's waiting sorted set, KEYS[2] the set of Shows with Buyers waiting.
-- ARGV[1] the account ID, ARGV[2] the Show ID, ARGV[3] when the waiting set expires (unix seconds),
-- ARGV[4] the raffle score of a countdown join, or '' for a join after the opening.
-- An arrival score is this server's clock in microseconds: one clock for every app copy, exact in
-- a double (below 2^53), and above every raffle score (below 1).
-- Returns {1 if added now or 0 if already there, the 0-based rank}.
local score = ARGV[4]
if score == '' then
  local time = redis.call('TIME')
  score = time[1] * 1000000 + time[2]
end
local added = redis.call('ZADD', KEYS[1], 'NX', score, ARGV[1])
redis.call('SADD', KEYS[2], ARGV[2])
redis.call('EXPIREAT', KEYS[1], ARGV[3])
return {added, redis.call('ZRANK', KEYS[1], ARGV[1])}
