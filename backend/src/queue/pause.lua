#!lua
-- Change why one Show's queue is paused, only from what the caller read (low-level 9), so of two
-- copies that saw the same thing one says it.
-- KEYS[1] the paused string, KEYS[2] the Show's waiting sorted set (its expiry).
-- ARGV[1] the reason it should have now, or '' for not paused; ARGV[2] the reason to set, or ''
-- to remove it.
-- Returns 1 if changed.
local now = redis.call('GET', KEYS[1]) or ''
if now ~= ARGV[1] then
  return 0
end
if ARGV[2] == '' then
  redis.call('DEL', KEYS[1])
  return 1
end
redis.call('SET', KEYS[1], ARGV[2], 'KEEPTTL')
local expires = redis.call('EXPIRETIME', KEYS[2])
if expires > 0 then
  redis.call('EXPIREAT', KEYS[1], expires)
end
return 1
