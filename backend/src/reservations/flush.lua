#!lua flags=allow-oom
-- Publish one Show's changed Seats as one message with the next version (low-level 9, "before
-- publishing"). One atomic step, so every app copy may run it: a second one finds nothing and sends
-- nothing. No leader.
-- `allow-oom`: on a full store a release still frees Seats, and the open seat maps must hear it.
-- KEYS[1] the Show's pending map (Seat index to `r<end time in ms>`, `a` or `b`), KEYS[2] the Show's
-- version, KEYS[3] the set of Shows with pending changes.
-- ARGV[1] the Show ID, ARGV[2] the channel.
-- Returns 1 when a message was published, else 0.
redis.call('SREM', KEYS[3], ARGV[1])
local pending = redis.call('HGETALL', KEYS[1])
if #pending == 0 then
  return 0
end
redis.call('DEL', KEYS[1])
local version = redis.call('INCR', KEYS[2])
redis.call('PEXPIRE', KEYS[2], 86400000)
local reserved, available, booked = {}, {}, {}
for i = 1, #pending, 2 do
  local seat, state = pending[i], pending[i + 1]
  if state == 'a' then
    available[#available + 1] = seat
  elseif state == 'b' then
    booked[#booked + 1] = seat
  else
    reserved[#reserved + 1] = '[' .. seat .. ',' .. string.sub(state, 2) .. ']'
  end
end
-- The JSON is written here by hand: `cjson` writes an empty list as `{}`.
redis.call('PUBLISH', ARGV[2],
  '{"v":' .. version ..
  ',"reserved":[' .. table.concat(reserved, ',') ..
  '],"available":[' .. table.concat(available, ',') ..
  '],"booked":[' .. table.concat(booked, ',') .. ']}')
return 1
