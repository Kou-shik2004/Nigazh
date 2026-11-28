#!lua
-- Count one account on a device cookie for a Show (3.9; low-level 9). One atomic step, so two new
-- accounts can never both take the last slot.
-- KEYS[1] the set of accounts seen on this device for this Show.
-- ARGV[1] the account ID, ARGV[2] how many accounts the set may hold, ARGV[3] when it expires
-- (unix seconds).
-- Returns 1 if the account is in the set now, 0 if the set is full without it.
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 0 then
  if redis.call('SCARD', KEYS[1]) >= tonumber(ARGV[2]) then
    return 0
  end
  redis.call('SADD', KEYS[1], ARGV[1])
end
redis.call('EXPIREAT', KEYS[1], ARGV[3])
return 1
