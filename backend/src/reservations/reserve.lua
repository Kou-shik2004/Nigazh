#!lua
-- Reserve Seats (3.1, 3.2; low-level 9). One atomic step, so two Buyers can never hold one Seat.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] the Buyer's Reservation hash,
-- KEYS[3] the set of Shows with reserved Seats, KEYS[4..] one lock key per requested Seat.
-- ARGV[1] the new Reservation ID, ARGV[2] the lock life in ms, ARGV[3] the Reservation length in ms,
-- ARGV[4] the Show ID, ARGV[5] the lock key prefix (`reservations:lock:<showId>:`),
-- ARGV[6..] the requested Seat indexes, in index order and in the order of KEYS[4..].
-- The old Seats' lock keys are built here from ARGV[5], not passed in KEYS: this runs on the one kept
-- store of 3.11. A clustered store would need them declared (or one hash tag per Show).
-- Returns {1, Reservation ID, end time in ms, what happened: 'created', 'replaced' or 'unchanged'},
-- or {0} when a Seat is held: nothing was written.
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local ends_ms = now_ms + tonumber(ARGV[3])
-- The requested Seats as one text: what the hash keeps.
local seats_text = table.concat(ARGV, ',', 6)

-- The same Seats asked again while the Reservation lasts: the same Reservation, nothing written, so
-- a repeat never stretches the hold.
local own_id = redis.call('HGET', KEYS[2], 'id')
-- A Reservation that ended but is still in its lock grace is not live: asking again starts a new one.
local own_live = false
if own_id then
  local own_ends_ms = tonumber(redis.call('HGET', KEYS[2], 'ends_ms'))
  own_live = own_ends_ms > now_ms
  if own_live and redis.call('HGET', KEYS[2], 'seats') == seats_text then
    return {1, own_id, own_ends_ms, 'unchanged'}
  end
end

-- Check every Seat first, so that a taken Seat leaves nothing behind (all or none). A Seat the Buyer
-- holds through their own earlier Reservation is theirs to ask for again.
for i = 4, #KEYS do
  local holder = redis.call('GET', KEYS[i])
  if holder and holder ~= own_id then
    return {0}
  end
end

-- The new set replaces the old one: free the old Seats it no longer asks for. A lock that holds
-- another ID is another Buyer's now (the old one ended and was taken), so it stays, with its member.
if own_id then
  local wanted = {}
  for i = 6, #ARGV do
    wanted[ARGV[i]] = true
  end
  for seat in string.gmatch(redis.call('HGET', KEYS[2], 'seats'), '[^,]+') do
    if not wanted[seat] then
      local lock = ARGV[5] .. seat
      if redis.call('GET', lock) == own_id then
        redis.call('DEL', lock)
        redis.call('ZREM', KEYS[1], seat)
      end
    end
  end
end

for i = 4, #KEYS do
  redis.call('SET', KEYS[i], ARGV[1], 'PX', ARGV[2])
  redis.call('ZADD', KEYS[1], ends_ms, ARGV[i + 2])
end
-- The sorted set ends a day after its last write (low-level 9): its members are trimmed by score,
-- so the key only has to go away once a Show has no Reservation any more.
redis.call('PEXPIRE', KEYS[1], 86400000)
redis.call('HSET', KEYS[2], 'id', ARGV[1], 'ends_ms', ends_ms, 'seats', seats_text)
redis.call('PEXPIRE', KEYS[2], ARGV[2])
redis.call('SADD', KEYS[3], ARGV[4])
return {1, ARGV[1], ends_ms, own_live and 'replaced' or 'created'}
