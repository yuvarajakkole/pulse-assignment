"""Billing tests required by the assessment:
1. Two heartbeats in the same minute bill INR 1 total.
2. The call auto-ends when the balance reaches zero (no negative balance).
"""
import os
import sqlite3
import tempfile

os.environ["PULSE_DB"] = os.path.join(tempfile.mkdtemp(), "test.db")
DB_PATH = os.environ["PULSE_DB"]

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


class FakeClock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t

    def advance(self, seconds):
        self.t += seconds


def authed_client():
    clock = FakeClock()
    app.state.now = clock
    code = client.post("/auth/otp/request", json={"phone": "+910000000001"}).json()["dev_code"]
    token = client.post("/auth/otp/verify", json={"phone": "+910000000001", "code": code}).json()["token"]
    # isolate each test: reset the seeded caller's balance and end stale calls
    with sqlite3.connect(DB_PATH) as db:
        db.execute("UPDATE users SET balance = 0")
        db.execute("UPDATE calls SET status = 'ended_by_user' WHERE status = 'active'")
    return {"Authorization": f"Bearer {token}"}, clock


def test_double_heartbeat_bills_one_rupee():
    headers, clock = authed_client()
    client.post("/wallet/topups", json={"amount": 5}, headers=headers)
    call = client.post("/calls", json={"listener_id": 1}, headers=headers).json()
    clock.advance(10)
    r1 = client.post(f"/calls/{call['id']}/heartbeat", headers=headers).json()
    clock.advance(15)  # still inside the first started minute
    r2 = client.post(f"/calls/{call['id']}/heartbeat", headers=headers).json()
    assert r1["billed"] == 1 and r2["billed"] == 1
    assert r2["balance"] == 4
    assert r2["status"] == "active"


def test_61_second_call_bills_two_rupees():
    headers, clock = authed_client()
    client.post("/wallet/topups", json={"amount": 5}, headers=headers)
    call = client.post("/calls", json={"listener_id": 1}, headers=headers).json()
    clock.advance(61)
    r = client.post(f"/calls/{call['id']}/heartbeat", headers=headers).json()
    assert r["billed"] == 2
    assert r["balance"] == 3


def test_auto_end_at_zero_balance():
    headers, clock = authed_client()
    client.post("/wallet/topups", json={"amount": 1}, headers=headers)
    call = client.post("/calls", json={"listener_id": 1}, headers=headers).json()
    clock.advance(61)  # second minute would exceed the balance
    r = client.post(f"/calls/{call['id']}/heartbeat", headers=headers).json()
    assert r["status"] == "ended_no_balance"
    assert r["balance"] == 0  # never negative
    # further heartbeats are no-ops on an ended call
    r2 = client.post(f"/calls/{call['id']}/heartbeat", headers=headers).json()
    assert r2["billed"] == r["billed"]


def test_double_tap_start_is_idempotent():
    headers, clock = authed_client()
    client.post("/wallet/topups", json={"amount": 5}, headers=headers)
    body = {"listener_id": 1, "client_request_id": "tap-123"}
    c1 = client.post("/calls", json=body, headers=headers).json()
    c2 = client.post("/calls", json=body, headers=headers).json()
    assert c1["id"] == c2["id"]
