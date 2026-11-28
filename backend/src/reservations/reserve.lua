#!lua
-- Reserve Seats (3.1, 3.2; low-level 9). One atomic step, so two Buyers can never hold one Seat.
-- KEYS[1] the Show's reserved sorted set, KEYS[2] the Buyer's Reservation hash,
-- KEYS[3] the set of Shows with reserved Seats, KEYS[4] the Show's pending map of changed Seats,
-- KEYS[5] the set of Shows with pending changes, KEYS[6] the Show's sold Seats,
-- KEYS[7] the Show's end times by account (the grab-and-release count reads it, 12-08),
-- KEYS[8] the account's grab-and-release count for the Show,
-- KEYS[9..] (mode 'seats' only) one lock key per requested Seat.
-- Every Seat that changes is written into the pending map in this same step (low-level 9), so the
-- next flush publishes it: `r<end time in ms>` for a Seat reserved, `a` for one freed.
-- ARGV[1] the new Reservation ID, ARGV[2] the lock life in ms of a new hold (a change of Seats keeps
-- the hold's end: its locks live to that end plus the grace, ARGV[2] - ARGV[3]), ARGV[3] the
-- Reservation length in ms,
-- ARGV[4] the Show ID, ARGV[5] the lock key prefix (`reservations:lock:<showId>:`), ARGV[6] the mode,
-- ARGV[7] the account ID, ARGV[8] the grab-and-release count's life in ms.
--   Mode 'seats': ARGV[9..] the requested Seat indexes, in index order and in the order of KEYS[9..].
--   Mode 'best' (3.1, best available): ARGV[9] the count, ARGV[10] the Block's first Seat index,
--   ARGV[11] its rows, ARGV[12] its Seats per row, ARGV[13] its ID, ARGV[14..] the Block's booked Seat
--   indexes. The script picks the Seats itself, so the pick and the locks are one step.
-- The lock keys of old and picked Seats are built here from ARGV[5], not passed in KEYS: this runs on
-- the one kept store of 3.11. A clustered store would need them declared (or one hash tag per Show).
-- Returns {1, Reservation ID, end time in ms, what happened: 'created', 'replaced' or 'unchanged',
-- the Seat indexes as one text}, or {0} when nothing was written: a Seat is held (mode 'seats'), or
-- no row has that many free Seats side by side (mode 'best').
local time = redis.call('TIME')
local now_ms = time[1] * 1000 + math.floor(time[2] / 1000)
local ends_ms = now_ms + tonumber(ARGV[3])
local mode = ARGV[6]

-- What the Buyer asked, as one text: a repeat of it is the same Reservation.
local seats = {}
local asked
if mode == 'seats' then
  for i = 9, #ARGV do
    seats[#seats + 1] = ARGV[i]
  end
  asked = table.concat(seats, ',')
else
  asked = 'best:' .. ARGV[13] .. ':' .. ARGV[9]
end

-- The same request asked again while the Reservation lasts: the same Reservation, nothing written, so
-- a repeat never stretches the hold (and in mode 'best' never picks again).
local own_id = redis.call('HGET', KEYS[2], 'id')
-- A Reservation that ended but is still in its lock grace is not live: asking again starts a new one.
local own_live = false
if own_id then
  local own_ends_ms = tonumber(redis.call('HGET', KEYS[2], 'ends_ms'))
  own_live = own_ends_ms > now_ms
  if own_live and redis.call('HGET', KEYS[2], 'asked') == asked then
    return {1, own_id, own_ends_ms, 'unchanged', redis.call('HGET', KEYS[2], 'seats')}
  end
  -- A change of Seats while the hold lasts keeps its end time (Koushik, 28 Nov): changing Seats never
  -- adds time, so swapping between two sets cannot keep Seats blocked for ever (3.8). A paid hold is
  -- not kept: settle leaves its hash here, so a reserve after a payment is a new hold of full length.
  if own_live then
    local paid = false
    for seat in string.gmatch(redis.call('HGET', KEYS[2], 'seats'), '[^,]+') do
      if redis.call('SISMEMBER', KEYS[6], seat) == 1 then
        paid = true
      end
    end
    if not paid then
      ends_ms = own_ends_ms
    end
  end
end
-- The locks and the Buyer's hash live until the end and the grace after it (ARGV[2] - ARGV[3]).
local lock_ms = ends_ms - now_ms + tonumber(ARGV[2]) - tonumber(ARGV[3])

-- The Buyer's own earlier Reservation ended, and neither the sweep nor the count before this reserve
-- counted it yet (it ended between that count and this step): count it here, before the new end time
-- overwrites it (12-08 review). The same steps are in sweep.lua, release.lua and grab.lua.
if own_id and not own_live then
  local ended = redis.call('ZSCORE', KEYS[7], ARGV[7])
  if ended and tonumber(ended) <= now_ms then
    redis.call('ZREM', KEYS[7], ARGV[7])
    local paid = false
    for seat in string.gmatch(redis.call('HGET', KEYS[2], 'seats'), '[^,]+') do
      if redis.call('SISMEMBER', KEYS[6], seat) == 1 then
        paid = true
      end
    end
    if not paid then
      redis.call('INCR', KEYS[8])
      redis.call('PEXPIRE', KEYS[8], ARGV[8])
    end
  end
end

local locks = {}
if mode == 'seats' then
  -- Check every Seat first, so that a taken Seat leaves nothing behind (all or none). A Seat the Buyer
  -- holds through their own earlier Reservation is theirs to ask for again.
  for i = 9, #KEYS do
    local holder = redis.call('GET', KEYS[i])
    if holder and holder ~= own_id then
      return {0}
    end
    locks[#locks + 1] = KEYS[i]
  end
else
  -- Best available (3.1): the first row with a run of `count` free Seats side by side, and in it the
  -- run whose centre is nearest the row's centre; a tie goes to the lower Seat number. A Seat is free
  -- when it is not booked and has no lock, or its lock is the Buyer's own earlier Reservation.
  local count = tonumber(ARGV[9])
  local first = tonumber(ARGV[10])
  local rows = tonumber(ARGV[11])
  local per_row = tonumber(ARGV[12])
  local booked = {}
  for i = 14, #ARGV do
    booked[tonumber(ARGV[i])] = true
  end
  for row = 0, rows - 1 do
    local start = first + row * per_row
    local row_locks = {}
    for n = 0, per_row - 1 do
      row_locks[n + 1] = ARGV[5] .. (start + n)
    end
    local holders = redis.call('MGET', unpack(row_locks))
    local run = 0
    local best_start, best_distance
    for n = 0, per_row - 1 do
      local free = not booked[start + n] and (not holders[n + 1] or holders[n + 1] == own_id)
      if free then
        run = run + 1
      else
        run = 0
      end
      if run >= count then
        -- The run starts at `s` in the row; twice its distance from the row's centre, as an integer.
        local s = n - count + 1
        local distance = math.abs(2 * s + count - 1 - (per_row - 1))
        if best_distance == nil or distance < best_distance then
          best_start, best_distance = s, distance
        end
      end
    end
    if best_start then
      for k = 0, count - 1 do
        local seat = start + best_start + k
        seats[#seats + 1] = tostring(seat)
        locks[#locks + 1] = ARGV[5] .. seat
      end
      break
    end
  end
  if #seats == 0 then
    return {0}
  end
end
local seats_text = table.concat(seats, ',')

-- The new set replaces the old one: free the old Seats it no longer asks for. A lock that holds
-- another ID is another Buyer's now (the old one ended and was taken), so it stays, with its member.
if own_id then
  local wanted = {}
  for _, seat in ipairs(seats) do
    wanted[seat] = true
  end
  for seat in string.gmatch(redis.call('HGET', KEYS[2], 'seats'), '[^,]+') do
    if not wanted[seat] then
      local lock = ARGV[5] .. seat
      if redis.call('GET', lock) == own_id then
        redis.call('DEL', lock)
        redis.call('ZREM', KEYS[1], seat)
        -- A Seat the Buyer has paid for stays booked: it is never published as free.
        if redis.call('SISMEMBER', KEYS[6], seat) == 0 then
          redis.call('HSET', KEYS[4], seat, 'a')
        end
      end
    end
  end
end

for i, seat in ipairs(seats) do
  redis.call('SET', locks[i], ARGV[1], 'PX', lock_ms)
  redis.call('ZADD', KEYS[1], ends_ms, seat)
  -- A Seat the Buyer has just paid for (their own lock still lets this through) stays booked on
  -- the maps.
  if redis.call('SISMEMBER', KEYS[6], seat) == 0 then
    redis.call('HSET', KEYS[4], seat, 'r' .. ends_ms)
  end
end
redis.call('SADD', KEYS[5], ARGV[4])
-- The sorted set ends a day after its last write (low-level 9): its members are trimmed by score,
-- so the key only has to go away once a Show has no Reservation any more.
redis.call('PEXPIRE', KEYS[1], 86400000)
redis.call('HSET', KEYS[2], 'id', ARGV[1], 'ends_ms', ends_ms, 'seats', seats_text, 'asked', asked)
redis.call('PEXPIRE', KEYS[2], lock_ms)
redis.call('SADD', KEYS[3], ARGV[4])
-- The account's newest end time (a replace moves it): the sweep, the release and the count before a
-- reserve read it to count an end that came without a Booking once (3.8). Kept like the reserved set.
redis.call('ZADD', KEYS[7], ends_ms, ARGV[7])
redis.call('PEXPIRE', KEYS[7], 86400000)
return {1, ARGV[1], ends_ms, own_live and 'replaced' or 'created', seats_text}
