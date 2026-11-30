-- Removes what write runs left on the load test's own Shows (seed.sql) and frees their Seats.
SET statement_timeout = 0;
BEGIN;
CREATE TEMP TABLE sold ON COMMIT DROP AS
SELECT id FROM payment
WHERE show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1000) AS n);

DELETE FROM email
WHERE payment_id IN (SELECT id FROM sold)
   OR booking_id IN (SELECT id FROM booking WHERE payment_id IN (SELECT id FROM sold));
DELETE FROM ticket
WHERE booking_id IN (SELECT id FROM booking WHERE payment_id IN (SELECT id FROM sold));
DELETE FROM booking WHERE payment_id IN (SELECT id FROM sold);
DELETE FROM payment_seat WHERE payment_id IN (SELECT id FROM sold);
DELETE FROM payment WHERE id IN (SELECT id FROM sold);

UPDATE show_seat SET status = 'available'
WHERE status = 'booked'
  AND show_id IN (SELECT md5('loadtest-show-' || n)::uuid FROM generate_series(1, 1000) AS n);
COMMIT;
ANALYZE payment, payment_seat, booking, ticket, email, show_seat;
