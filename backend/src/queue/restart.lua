#!lua
-- The kept store came back empty (3.11; low-level 9): pause the queued Shows on sale and leave the
-- marker, in one atomic step, so no copy sees the marker before the pauses are there.
-- KEYS[1] the marker, KEYS[2] the set of Shows with Buyers waiting, KEYS[3..] each Show's paused
-- string. ARGV: for each Show in the same order, its ID and when its queue keys expire.
-- Returns 1 if this call did it, 0 if the marker was there already.
if redis.call('EXISTS', KEYS[1]) == 1 then
  return 0
end
for i = 3, #KEYS do
  local at = (i - 3) * 2
  redis.call('SET', KEYS[i], 'store', 'EXAT', ARGV[at + 2])
  -- Listed, so the once-a-second run resumes it even if nobody has joined again.
  redis.call('SADD', KEYS[2], ARGV[at + 1])
end
local time = redis.call('TIME')
redis.call('SET', KEYS[1], time[1] * 1000 + math.floor(time[2] / 1000))
return 1
