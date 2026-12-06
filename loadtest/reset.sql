-- Removes what write runs left on the load test's own Shows (seed.sql) and frees their Seats.
SET statement_timeout = 0;
BEGIN;
CREATE TEMP TABLE sold ON COMMIT DROP AS
SELECT id FROM payment
WHERE show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1001) AS n);

DELETE FROM email
WHERE payment_id IN (SELECT id FROM sold)
   OR booking_id IN (SELECT id FROM booking WHERE payment_id IN (SELECT id FROM sold));
DELETE FROM ticket
WHERE booking_id IN (SELECT id FROM booking WHERE payment_id IN (SELECT id FROM sold));
DELETE FROM booking WHERE payment_id IN (SELECT id FROM sold);
DELETE FROM payment_seat WHERE payment_id IN (SELECT id FROM sold);
DELETE FROM payment WHERE id IN (SELECT id FROM sold);

-- The rush and demo runs' Shows go back to no queue: a queued Show on sale when the stores are emptied is paused as
-- after a store restart (3.11), and its joins then get raffle places.
UPDATE show SET queue_enabled = false, booking_opens_at = now() - interval '1 day'
WHERE id IN (md5('loadtest-show-13')::uuid, md5('loadtest-show-1001')::uuid) AND queue_enabled;

UPDATE show_seat SET status = 'available'
WHERE status = 'booked'
  AND show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1001) AS n);
COMMIT;
ANALYZE payment, payment_seat, booking, ticket, email, show_seat;
