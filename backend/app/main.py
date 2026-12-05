"""Pulse - paid audio-call MVP (backend).

Server is the source of truth for balance and billing.
Stack: FastAPI + SQLite (stdlib sqlite3).
"""
import os
import random
import sqlite3
import time
import uuid
from contextlib import closing

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel

DB_PATH = os.environ.get("PULSE_DB", "pulse.db")

OTP_TTL_SECONDS = 5 * 60          # mock OTP expiry
HEARTBEAT_PRICE_PER_STARTED_MIN = 1  # INR per started minute

SEED_CALLER_PHONE = "+910000000001"
SEED_LISTENER_NAME = "Asha"

app = FastAPI(title="Pulse API")


def get_db():
    db = sqlite3.connect(DB_PATH)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    try:
        yield db
        db.commit()
    finally:
        db.close()


def now_ts() -> float:
    """Server-side clock. Tests may monkeypatch app.state.now."""
    return getattr(app.state, "now", time.time)()


def init_db():
    with closing(sqlite3.connect(DB_PATH)) as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                phone TEXT PRIMARY KEY,
                balance INTEGER NOT NULL DEFAULT 0  -- INR, server-owned
            );
            CREATE TABLE IF NOT EXISTS listeners (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS otps (
                phone TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS tokens (
                token TEXT PRIMARY KEY,
                phone TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY,
                caller_phone TEXT NOT NULL,
                listener_id INTEGER NOT NULL,
                client_request_id TEXT UNIQUE,  -- idempotency key (double-tap safe)
                started_at REAL NOT NULL,
                ended_at REAL,
                status TEXT NOT NULL DEFAULT 'active',  -- active | ended_by_user | ended_no_balance
                start_balance INTEGER NOT NULL,
                billed INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        db.execute(
            "INSERT OR IGNORE INTO users (phone, balance) VALUES (?, 0)",
            (SEED_CALLER_PHONE,),
        )
        db.execute(
            "INSERT OR IGNORE INTO listeners (id, name) VALUES (1, ?)",
            (SEED_LISTENER_NAME,),
        )
        db.commit()


init_db()


# ---------- auth ----------

class OtpRequest(BaseModel):
    phone: str


class OtpVerify(BaseModel):
    phone: str
    code: str


@app.post("/auth/otp/request")
def otp_request(body: OtpRequest, db=Depends(get_db)):
    user = db.execute("SELECT phone FROM users WHERE phone = ?", (body.phone,)).fetchone()
    if not user:
        raise HTTPException(404, "unknown phone (seeded caller is %s)" % SEED_CALLER_PHONE)
    code = "%06d" % random.randint(0, 999999)
    db.execute(
        "INSERT INTO otps (phone, code, expires_at) VALUES (?, ?, ?) "
        "ON CONFLICT(phone) DO UPDATE SET code = excluded.code, expires_at = excluded.expires_at",
        (body.phone, code, now_ts() + OTP_TTL_SECONDS),
    )
    # Mock SMS: the code is only ever returned in this dev-only field / server log.
    print(f"[mock-sms] OTP for {body.phone}: {code}")
    return {"sent": True, "dev_code": code}


@app.post("/auth/otp/verify")
def otp_verify(body: OtpVerify, db=Depends(get_db)):
    row = db.execute("SELECT code, expires_at FROM otps WHERE phone = ?", (body.phone,)).fetchone()
    if not row or row["expires_at"] < now_ts() or row["code"] != body.code:
        raise HTTPException(401, "invalid or expired code")
    db.execute("DELETE FROM otps WHERE phone = ?", (body.phone,))
    token = uuid.uuid4().hex
    db.execute("INSERT INTO tokens (token, phone) VALUES (?, ?)", (token, body.phone))
    return {"token": token}


def current_user(authorization: str = Header(default=""), db=Depends(get_db)):
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing bearer token")
    row = db.execute("SELECT phone FROM tokens WHERE token = ?", (authorization[7:],)).fetchone()
    if not row:
        raise HTTPException(401, "invalid token")
    return row["phone"]


# ---------- wallet ----------

class TopUp(BaseModel):
    amount: int


@app.get("/wallet")
def wallet(phone: str = Depends(current_user), db=Depends(get_db)):
    row = db.execute("SELECT balance FROM users WHERE phone = ?", (phone,)).fetchone()
    return {"phone": phone, "balance": row["balance"]}


@app.post("/wallet/topups")
def top_up(body: TopUp, phone: str = Depends(current_user), db=Depends(get_db)):
    if body.amount <= 0:
        raise HTTPException(400, "amount must be positive")
    db.execute("UPDATE users SET balance = balance + ? WHERE phone = ?", (body.amount, phone))
    row = db.execute("SELECT balance FROM users WHERE phone = ?", (phone,)).fetchone()
    return {"phone": phone, "balance": row["balance"]}


# ---------- calls + billing ----------

class CallStart(BaseModel):
    listener_id: int
    client_request_id: str | None = None


def call_state(row):
    return {
        "id": row["id"],
        "status": row["status"],
        "listener_id": row["listener_id"],
        "elapsed_seconds": int((row["ended_at"] or now_ts()) - row["started_at"]),
        "billed": row["billed"],
    }


def settle_call(db, row):
    """Recompute billing from server clock; auto-end at zero balance.

    INR 1 per *started* minute: 61s -> 2. Re-heartbeats within the same
    minute recompute the same figure, so nothing double-charges.
    """
    if row["status"] != "active":
        return row
    elapsed = now_ts() - row["started_at"]
    started_minutes = int(elapsed // 60) + 1
    billed = min(started_minutes, row["start_balance"])
    balance = row["start_balance"] - billed
    status = "ended_no_balance" if balance <= 0 else "active"
    ended_at = now_ts() if status != "active" else None
    db.execute(
        "UPDATE calls SET billed = ?, status = ?, ended_at = ? WHERE id = ?",
        (billed, status, ended_at, row["id"]),
    )
    db.execute("UPDATE users SET balance = ? WHERE phone = ?", (balance, row["caller_phone"]))
    return db.execute("SELECT * FROM calls WHERE id = ?", (row["id"],)).fetchone()


def get_call(db, call_id, phone):
    row = db.execute("SELECT * FROM calls WHERE id = ? AND caller_phone = ?", (call_id, phone)).fetchone()
    if not row:
        raise HTTPException(404, "call not found")
    return row


@app.post("/calls", status_code=201)
def start_call(body: CallStart, phone: str = Depends(current_user), db=Depends(get_db)):
    # Double-tap safe: same client_request_id returns the same call.
    if body.client_request_id:
        existing = db.execute(
            "SELECT * FROM calls WHERE client_request_id = ?", (body.client_request_id,)
        ).fetchone()
        if existing:
            return call_state(existing)
    if not db.execute("SELECT id FROM listeners WHERE id = ?", (body.listener_id,)).fetchone():
        raise HTTPException(404, "listener not found")
    active = db.execute(
        "SELECT * FROM calls WHERE caller_phone = ? AND status = 'active'", (phone,)
    ).fetchone()
    if active:
        return call_state(active)  # one active call per caller; return the live one
    user = db.execute("SELECT balance FROM users WHERE phone = ?", (phone,)).fetchone()
    if user["balance"] <= 0:
        raise HTTPException(402, "insufficient balance; top up first")
    call_id = uuid.uuid4().hex
    db.execute(
        "INSERT INTO calls (id, caller_phone, listener_id, client_request_id, started_at, start_balance)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (call_id, phone, body.listener_id, body.client_request_id, now_ts(), user["balance"]),
    )
    return call_state(db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone())


@app.post("/calls/{call_id}/heartbeat")
def heartbeat(call_id: str, phone: str = Depends(current_user), db=Depends(get_db)):
    row = settle_call(db, get_call(db, call_id, phone))
    balance = db.execute("SELECT balance FROM users WHERE phone = ?", (phone,)).fetchone()["balance"]
    state = call_state(row)
    state["balance"] = balance
    return state


@app.post("/calls/{call_id}/end")
def end_call(call_id: str, phone: str = Depends(current_user), db=Depends(get_db)):
    row = settle_call(db, get_call(db, call_id, phone))
    if row["status"] == "active":
        db.execute("UPDATE calls SET status = 'ended_by_user', ended_at = ? WHERE id = ?", (now_ts(), call_id))
        row = db.execute("SELECT * FROM calls WHERE id = ?", (call_id,)).fetchone()
    balance = db.execute("SELECT balance FROM users WHERE phone = ?", (phone,)).fetchone()["balance"]
    state = call_state(row)
    state["balance"] = balance
    return state
