-- The demo run's Show (V1.1 ticket 10): Show 1001, the largest a Venue may hold (15,000 Seats, A3), in 6 Blocks of 25
-- rows of 100 Seats. Its ID follows seed.sql's names, so reset.sql and verify.sql count it with the others. Needs
-- seed.sql first (its Organizers and Buyers). Safe to run again: the Show's booking times are set by demo-prepare.sh.
SET statement_timeout = 0;
BEGIN;

INSERT INTO show (id, organizer_id, venue_id, name, performer, description, starts_at,
                  booking_opens_at, booking_closes_at, refund_deadline)
SELECT md5('loadtest-show-1001')::uuid, md5('loadtest-organizer-0')::uuid, v.id,
       'Monsoon Frequencies: Arena Night', 'Monsoon Frequencies',
       'A made-up Show for the 10,000-Buyer demo on staging: one sale, one queue, every Seat.',
       now() + interval '60 days', now() + interval '1 day', now() + interval '60 days' - interval '1 hour',
       now() + interval '57 days'
FROM venue v ORDER BY v.city, v.name LIMIT 1
ON CONFLICT DO NOTHING;

INSERT INTO show_block (id, show_id, position, name, row_count, seats_per_row, price)
SELECT md5('loadtest-block-1001-' || position)::uuid, md5('loadtest-show-1001')::uuid,
       position, 'Block ' || (position + 1), 25, 100, (ARRAY[4000, 3000, 2500, 2000, 1500, 1000])[position + 1]
FROM generate_series(0, 5) AS position
ON CONFLICT DO NOTHING;

-- The app's own numbering (shows/repository.py): Block by Block, row by row, from 0.
INSERT INTO show_seat (show_id, show_block_id, row_label, seat_number, seat_index)
SELECT b.show_id, b.id, chr(64 + r), s, b.position * 2500 + (r - 1) * 100 + (s - 1)
FROM show_block b
CROSS JOIN generate_series(1, 25) AS r
CROSS JOIN generate_series(1, 100) AS s
WHERE b.show_id = md5('loadtest-show-1001')::uuid
ON CONFLICT DO NOTHING;

COMMIT;
ANALYZE show, show_block, show_seat;
