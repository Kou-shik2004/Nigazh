#!lua
-- The account's grab-and-release count for one Show, read before a reserve (3.8, 12-08). One atomic
-- step. The sweep counts an ended Reservation within about a second; a script that reserves again
-- inside that second would overwrite the old end with its new one, so an end the sweep has not
-- reached yet is counted here first, the same way (the same steps in sweep.lua, release.lua
-- and reserve.lua; each count gives the count its full life again).
-- KEYS[1] the Show's end times by account, KEYS[2] the account's Reservation hash,
-- KEYS[3] the Show's sold Seats, KEYS[4] the account's count.
-- ARGV[1] the account ID, ARGV[2] the count's life in ms.
-- Returns {the count, its milliseconds left (0 with no count)}.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local ends = redis.call('ZSCORE', KEYS[1], ARGV[1])
if ends and tonumber(ends) <= now_ms then
  redis.call('ZREM', KEYS[1], ARGV[1])
  local seats_text = redis.call('HGET', KEYS[2], 'seats')
  if seats_text then
    local paid = false
    for seat in string.gmatch(seats_text, '[^,]+') do
      if redis.call('SISMEMBER', KEYS[3], seat) == 1 then
        paid = true
      end
    end
    if not paid then
      redis.call('INCR', KEYS[4])
      redis.call('PEXPIRE', KEYS[4], ARGV[2])
    end
  end
end
local count = tonumber(redis.call('GET', KEYS[4]) or '0')
local left = redis.call('PTTL', KEYS[4])
if left < 0 then
  left = 0
end
return {count, left}
