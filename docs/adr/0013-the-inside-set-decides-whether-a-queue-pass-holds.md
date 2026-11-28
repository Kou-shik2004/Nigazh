# The set of Buyers inside decides whether a queue pass holds

The queue pass is signed (HMAC), so the server can read it without a store. The signature alone does not say that the
pass still holds. A pass ends when the Booking is made, when the Reservation ends, on a release, or after 5 minutes with
no Reservation, and a Reservation can run past the time written in the pass. So reserving on a queued Show needs both:
the account's own signature, and a place in the Show's `inside` sorted set that has not ended. The score there is the
end that counts.

The kept store keeps nothing on disk, so a restart empties the set while Buyers still hold passes. The app marks the
time it found the store empty. A pass let in before that time, and not past its signed end, puts its Buyer back into the
set on their next reserve. A pass let in after it gets no such help: only the let-in puts a Buyer inside.

Cost: a Buyer who booked or released just before the restart, and whose signed end has not passed, can be put back
inside once, so they get one more turn of at most 5 minutes. The ticket limit still applies. A list of ended passes
would close this, but it would be lost in the same restart.

Rejected: trusting the signature and its end alone (a released or booked pass would keep working, and a Reservation that
outlasts the pass would be cut off); saving the store to disk (it would load old Seat locks and places after a restart).
