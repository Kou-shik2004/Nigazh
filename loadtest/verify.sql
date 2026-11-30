-- The stored state after a write run (standard 14, Correctness under load; CIN4): the HTTP answers are
-- not the truth. Any broken rule ends it with an error; then the counts are printed.
CREATE TEMP VIEW run_show AS
SELECT md5('loadtest-show-' || n)::uuid AS id FROM generate_series(1, 1000) AS n;
CREATE TEMP VIEW run_payment AS
SELECT p.* FROM payment p JOIN run_show s ON s.id = p.show_id;
CREATE TEMP VIEW run_seat AS
SELECT ss.* FROM show_seat ss JOIN run_show s ON s.id = ss.show_id;

CREATE TEMP TABLE broken AS
SELECT 'a Seat in two paid payments' AS rule, count(*) AS found FROM (
    SELECT ps.show_seat_id FROM payment_seat ps JOIN run_payment p ON p.id = ps.payment_id
    WHERE p.status = 'paid' GROUP BY ps.show_seat_id HAVING count(*) > 1) AS twice
UNION ALL
SELECT 'a Seat with two tickets', count(*) FROM (
    SELECT t.show_seat_id FROM ticket t JOIN run_seat ss ON ss.id = t.show_seat_id
    GROUP BY t.show_seat_id HAVING count(*) > 1) AS twice
UNION ALL
SELECT 'a booked Seat with no ticket', count(*) FROM run_seat ss
WHERE ss.status = 'booked' AND NOT EXISTS (SELECT FROM ticket t WHERE t.show_seat_id = ss.id)
UNION ALL
SELECT 'a ticket for a Seat that is not booked', count(*) FROM ticket t
JOIN run_seat ss ON ss.id = t.show_seat_id WHERE ss.status <> 'booked'
UNION ALL
SELECT 'a paid payment with no Booking', count(*) FROM run_payment p
WHERE p.status = 'paid' AND NOT EXISTS (SELECT FROM booking b WHERE b.payment_id = p.id)
UNION ALL
SELECT 'a Booking whose payment is not paid', count(*) FROM booking b
JOIN run_payment p ON p.id = b.payment_id WHERE p.status <> 'paid'
UNION ALL
SELECT 'a Booking without exactly its payment''s Seats', count(*) FROM booking b
JOIN run_payment p ON p.id = b.payment_id
WHERE (SELECT array_agg(t.show_seat_id ORDER BY t.show_seat_id) FROM ticket t WHERE t.booking_id = b.id)
      IS DISTINCT FROM
      (SELECT array_agg(ps.show_seat_id ORDER BY ps.show_seat_id) FROM payment_seat ps WHERE ps.payment_id = p.id)
UNION ALL
SELECT 'a paid payment never captured', count(*) FROM run_payment
WHERE status = 'paid' AND captured_at IS NULL;

\echo '--- Rules (found must be 0)'
TABLE broken;
\echo '--- Payments by status, reason, and whether reconciliation asked about them'
SELECT status, failure_reason, reconciled_at IS NOT NULL AS reconciled, count(*)
FROM run_payment GROUP BY 1, 2, 3 ORDER BY 1, 2, 3;
\echo '--- Bookings, and the rate they were made at'
SELECT count(*) AS bookings,
       round(extract(epoch FROM max(b.created_at) - min(b.created_at))::numeric, 1) AS seconds,
       round(((count(*) - 1) / nullif(extract(epoch FROM max(b.created_at) - min(b.created_at)), 0))::numeric, 2)
           AS a_second
FROM booking b JOIN run_payment p ON p.id = b.payment_id;

DO $$
BEGIN
    IF EXISTS (SELECT FROM broken WHERE found > 0) THEN
        RAISE EXCEPTION 'the stored state breaks a rule';
    END IF;
END $$;
