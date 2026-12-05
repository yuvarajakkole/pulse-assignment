# Pulse — Mobile + Backend Engineering Assessment (KNV-ENG-2026-001)

A compact paid audio-call app: a caller spends wallet credits to talk to a
listener, billed ₹1 per started minute. Media is mocked — no WebRTC, no real
audio. The server is the single source of truth for balance and billing.

**Chosen track:** React Native with Expo (fallback track — no Mac available
for iOS/SwiftUI, and this runs on a physical Android phone via Expo Go).
**Backend:** Python + FastAPI + SQLite (brief allows any language).

## Repo layout

- `backend/` — FastAPI app (`app/main.py`) and pytest suite (`tests/`)
- `mobile/` — Expo React Native client (`App.js`)

## Backend

Requires Python 3.10+.

```bash
cd backend
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

The DB (`pulse.db`) is created on first run and seeded with:

- Caller `+910000000001`, balance ₹0
- Listener **Asha** (id `1`)

### API

| Endpoint | Body | Notes |
|---|---|---|
| `POST /auth/otp/request` | `{ "phone" }` | Mock SMS — code is returned in `dev_code` (dev-only) and printed to the server log. 5-min expiry. |
| `POST /auth/otp/verify` | `{ "phone", "code" }` | Returns a bearer `token`. |
| `GET /wallet` | — | Caller balance (server truth). |
| `POST /wallet/topups` | `{ "amount" }` | Mock top-up; credits the wallet. |
| `POST /calls` | `{ "listener_id", "client_request_id?" }` | Starts a call. Idempotent on `client_request_id` (double-tap safe) and one active call per caller. 402 if balance is 0. |
| `POST /calls/:id/heartbeat` | — | Client sends ~every 15s. Bills ₹1 per started minute (61s → ₹2); repeat heartbeats in the same minute bill nothing extra. Auto-ends the call at zero balance. |
| `POST /calls/:id/end` | — | Ends the call; final charge is settled server-side. |

### Tests

```bash
cd backend
pytest
```

Covers: double-heartbeat bills ₹1, a 61s call bills ₹2, auto-end at zero
balance (never negative), idempotent double-tap start.

## Mobile client (Expo)

Requires Node 18+ and the Expo Go app on an Android phone on the same Wi-Fi.

```bash
cd mobile
npm install
# edit API_URL in App.js to http://<your-computer-LAN-IP>:8000
npx expo start
```

Scan the QR code with Expo Go. Flow: log in with `+910000000001` (tap "Send
OTP" — the dev code appears on screen), top up ₹5, call Asha, watch the
balance tick down from the server, end the call or let it auto-end at zero.

## Demo video checklist (3–5 min)

1. Log in with the seeded caller (OTP shown as dev code).
2. Top up ₹5.
3. Start a call to Asha — balance ticking from the server on the heartbeat.
4. Hang up, or top up ₹1 only and let it auto-end at zero.
