# NOTES

## Design decisions

- **Server is the only billing authority.** The client never computes
  charges; it sends a heartbeat every ~15s and displays whatever
  `balance`/`billed` the server returns.
- **Billing rule:** ₹1 per *started* minute, computed from the server clock
  as `floor(elapsed / 60) + 1`. Charging is recomputed from the call's
  `start_balance` on every heartbeat/end, so two heartbeats inside the same
  minute naturally bill ₹1 total — no separate "already charged this minute"
  flag to go wrong. When the billed amount reaches the starting balance the
  call is marked `ended_no_balance` and the balance floors at 0, never
  negative.
- **Double-tap safe start:** the client disables the button while a start is
  in flight *and* sends a `client_request_id`; the server returns the
  existing call for a duplicate id. A second safety net enforces one active
  call per caller.
- **SQLite with plain SQL** — the data model is three tiny tables (users,
  otps, calls); an ORM would add ceremony without adding correctness here.
- **OTP is a mock:** the code is returned in a `dev_code` response field and
  printed to the server log, with a 5-minute expiry. No SMS vendor.
- **Tests use a fake server clock** (monkeypatched `app.state.now`) so a
  "61-second call" is tested instantly and deterministically, without the
  client influencing time.

## One thing the AI got wrong that I fixed by hand

The first version of the billing tests passed individually but failed when
the whole suite ran together: every test shared one seeded user row, so
balances leaked between tests and the "auto-end at zero" test silently
started with more money than it expected. I fixed it by explicitly resetting
the seeded caller's balance (and closing any stale active call) in the test
setup, so each test owns its starting state instead of inheriting the
previous one's leftovers.
