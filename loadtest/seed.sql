-- The load test's data (standard 14, Data; A3), by SQL and not through the API, for staging only:
-- 1,000 Shows of 5,000 Seats, the first one the sale, and 50,000 Buyers k6 signs tokens for.
-- IDs come from names (md5), so k6 works them out without asking. A second run adds nothing.
SET statement_timeout = 0;
BEGIN;

-- The Buyers. `loadtest_` is not a Clerk ID: the daily deletion finder leaves these rows out.
INSERT INTO account (clerk_user_id, email, name)
SELECT 'loadtest_' || n, 'loadtest_' || n || '@loadtest.invalid', 'Load Buyer ' || n
FROM generate_series(1, 50000) AS n
ON CONFLICT DO NOTHING;

INSERT INTO account (id, name, role)
SELECT md5('loadtest-organizer-' || n)::uuid, 'Load Organizer ' || n, 'organizer'
FROM generate_series(0, 9) AS n
ON CONFLICT DO NOTHING;

INSERT INTO organizer_profile (account_id, organization_name, phone, about, status)
SELECT md5('loadtest-organizer-' || n)::uuid, 'Load Organizer ' || n, '+91 80000 00000',
       'A made-up organizer of the load test.', 'approved'
FROM generate_series(0, 9) AS n
ON CONFLICT DO NOTHING;

-- Show 1 is the sale. The names and performers give search real words to match.
WITH venues AS (
    SELECT id, row_number() OVER (ORDER BY city, name) - 1 AS n, count(*) OVER () AS total FROM venue
), words AS (
    SELECT ARRAY['Monsoon', 'Harbour', 'Neon', 'Copper', 'Paper', 'Saltwater', 'Midnight', 'Winter',
                 'Courtyard', 'Rooftop'] AS first,
           ARRAY['Lanterns', 'Sessions', 'Ragas', 'Strings', 'Coast', 'Ferry', 'Frequencies',
                 'Echoes', 'Parade', 'Quartet'] AS second
), shows AS (
    SELECT n, now() + interval '90 days' + (n % 90) * interval '1 day' AS starts,
           words.first[1 + n % 10] || ' ' || words.second[1 + (n / 10) % 10] AS performer
    FROM generate_series(1, 1000) AS n CROSS JOIN words
)
INSERT INTO show (id, organizer_id, venue_id, name, performer, description, starts_at,
                  booking_opens_at, booking_closes_at, refund_deadline)
SELECT md5('loadtest-show-' || s.n)::uuid, md5('loadtest-organizer-' || s.n % 10)::uuid, v.id,
       s.performer || ' Live ' || s.n, s.performer, s.performer || ' live, made up for the load test.',
       s.starts, now() - interval '1 day', s.starts - interval '1 hour', s.starts - interval '3 days'
FROM shows s JOIN venues v ON v.n = s.n % v.total
ON CONFLICT DO NOTHING;

-- 5 Blocks of 20 rows of 50 Seats: 5,000 (a Block has at most 26 rows).
INSERT INTO show_block (id, show_id, position, name, row_count, seats_per_row, price)
SELECT md5('loadtest-block-' || n || '-' || position)::uuid, md5('loadtest-show-' || n)::uuid,
       position, 'Block ' || (position + 1), 20, 50, 500 + 500 * (4 - position)
FROM generate_series(1, 1000) AS n CROSS JOIN generate_series(0, 4) AS position
ON CONFLICT DO NOTHING;

-- The app's own numbering (shows/repository.py): Block by Block, row by row, from 0.
INSERT INTO show_seat (show_id, show_block_id, row_label, seat_number, seat_index)
SELECT b.show_id, b.id, chr(64 + r), s, b.position * 1000 + (r - 1) * 50 + (s - 1)
FROM show_block b
CROSS JOIN generate_series(1, 20) AS r
CROSS JOIN generate_series(1, 50) AS s
WHERE b.show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1000) AS n)
ON CONFLICT DO NOTHING;

COMMIT;
ANALYZE;
