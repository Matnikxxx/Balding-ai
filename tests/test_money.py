"""Milestone B acceptance tests: accounts, owner permissions, credits, orders, Unlimited, referrals."""
import io
import threading
from datetime import timedelta

import pytest
from PIL import Image

from balding import money, synth
from balding.models import Order, User, db, now
from conftest import Client, PW, do_scan, png

LONG = synth.render(synth.scenario_long())
WICK = synth.render(synth.scenario_wick_only())


def proof_png():
    return png(Image.new("RGB", (120, 80), (200, 200, 200)))  # synthetic proof image


def buy(customer, owner, package="STARTER", bank_ref=None, approve=True, proof=True):
    o = customer.post("/api/orders", json={"package": package}).json["order"]
    data = {"reference": o["reference"]}
    if proof:
        data["proof"] = (io.BytesIO(proof_png()), "proof.png")
    r = customer.post(f"/api/orders/{o['id']}/submit", data=data, content_type="multipart/form-data")
    assert r.status_code == 200 and r.json["message"] == "Payment submitted. We aim to review it within 24 hours."
    assert r.json["order"]["status"] == "PENDING"
    if approve:
        r = owner.post(f"/api/admin/orders/{o['id']}/approve", json={"bank_txn_ref": bank_ref or f"TXN{o['id']:06d}"})
        assert r.status_code == 200, r.json
    return o


@pytest.fixture()
def cust(app):
    c = Client(app)
    c.register("alice")
    return c


# ------------------------------------------------------------------ test 7: the money walk

def test_7_credit_walk(app, owner, cust):
    assert cust.me()["credits"] == 0                                   # new customer starts at exactly 0
    assert do_scan(cust, LONG, expect=402).json["error"] == "Buy credits to scan."
    o = buy(cust, owner, "STARTER")
    assert cust.me()["credits"] == 10                                  # approve Starter -> 10
    r = owner.post(f"/api/admin/orders/{o['id']}/approve", json={"bank_txn_ref": "TXN-AGAIN"})
    assert r.status_code == 409 and cust.me()["credits"] == 10         # approve again -> still 10
    s = do_scan(cust, WICK)
    assert s["result"]["decision"] == "NO_TRADE" and s["credits_used"] == 0
    assert cust.me()["credits"] == 10                                  # NO TRADE -> still 10
    s = do_scan(cust, LONG)
    assert s["result"]["decision"] == "LONG" and s["credits_used"] == 1
    assert cust.me()["credits"] == 9                                   # valid signal -> 9
    assert cust.get(f"/api/scans/{s['id']}").json["credits_used"] == 1
    assert cust.me()["credits"] == 9                                   # reopen/refresh -> still 9
    assert cust.post(f"/api/scans/{s['id']}/retry").status_code == 200 and cust.me()["credits"] == 9
    hist = cust.get("/api/history").json["history"]
    assert len(hist) == 1 and hist[0]["direction"] == "LONG" and hist[0]["outcome"] == "UNVERIFIED"
    ledger = cust.get("/api/wallet").json["ledger"]
    assert [e["delta"] for e in ledger] == [-1, 10]


def test_failed_scan_costs_nothing(app, owner, cust, monkeypatch):
    buy(cust, owner)
    monkeypatch.setenv("BALDING_SIMULATE_OUTAGE", "1")
    s = do_scan(cust, LONG)
    assert s["status"] == "failed" and cust.me()["credits"] == 10


def test_client_price_is_ignored(cust):
    o = cust.post("/api/orders", json={"package": "STARTER", "amount_cents": 1, "credits": 9999}).json["order"]
    assert o["amount"] == "R100" and o["credits"] == 10 and o["package"]["version"] == money.CATALOGUE_VERSION


def test_catalogue_matches_spec():
    rows = {r["code"]: r for r in money.catalogue()}
    want = {"STARTER": ("R100", 10, "R10.00", None), "PRO": ("R400", 50, "R8.00", "R100"),
            "GOLD": ("R700", 100, "R7.00", "R300"), "ELITE": ("R1,200", 150, "R8.00", "R300"),
            "DIAMOND": ("R2,000", 280, "R7.14 approx.", "R800")}
    for k, (price, cr, per, save) in want.items():
        assert (rows[k]["price"], rows[k]["credits"], rows[k]["per_credit"], rows[k]["saving"]) == (price, cr, per, save)
    assert rows["UNLIMITED"]["price"] == "R800" and rows["UNLIMITED"]["days"] == 30
    assert rows["GOLD"]["label"] == "Cheapest per credit" and rows["DIAMOND"]["label"] == "Largest pack"
    assert rows["ELITE"]["label"] is None and rows["PRO"]["label"] is None


# ------------------------------------------------------------------ test 8: who pays, who can act

def test_8_owner_and_unlimited_scan_free_but_customers_cannot_act(app, owner, cust):
    assert owner.me()["credits"] == 0
    s = do_scan(owner, LONG)
    assert s["result"]["decision"] == "LONG" and s["credits_used"] == 0 and owner.me()["credits"] == 0
    uid = cust.me()["id"]
    r = owner.post(f"/api/admin/users/{uid}/unlimited", json={"action": "extend", "reason": "test"})
    assert r.status_code == 200
    s = do_scan(cust, LONG)
    assert s["result"]["decision"] == "LONG" and s["credits_used"] == 0 and cust.me()["credits"] == 0
    # Unlimited never grants admin
    bob = Client(app)
    bob.register("bob")
    o = buy(bob, owner, approve=False)
    for c in (cust, bob):
        assert c.get("/api/admin/stats").status_code == 403
        assert c.post(f"/api/admin/orders/{o['id']}/approve", json={"bank_txn_ref": "X1234"}).status_code == 403
        assert c.post(f"/api/admin/users/{uid}/credits", json={"action": "set", "amount": 99, "reason": "x",
                                                                "op_id": "abcdefgh1"}).status_code == 403
    proof_id = bob.get(f"/api/orders/{o['id']}").json["order"]["proof_id"]
    assert bob.get(f"/api/proofs/{proof_id}").status_code == 200
    assert cust.get(f"/api/proofs/{proof_id}").status_code == 404
    assert owner.get(f"/api/proofs/{proof_id}").status_code == 200


def test_owner_is_not_made_by_email_or_first_signup(tmp_path):
    from balding.app import create_app
    app = create_app(tmp_path / "x", run_jobs_inline=True)
    c = Client(app)
    u = c.post("/api/auth/register", json={"email": "owner@baldingai.example", "username": "owner",
                                           "password": PW}).json["user"]
    assert u["is_owner"] is False and u["credits"] == 0
    assert c.get("/api/admin/stats").status_code == 403


def test_sensitive_owner_actions_need_fresh_password(app, owner, cust):
    with owner.c.session_transaction() as sess:
        sess["reauth_at"] = 0
    uid = cust.me()["id"]
    r = owner.post(f"/api/admin/users/{uid}/credits", json={"action": "add", "amount": 5, "reason": "x", "op_id": "op-fresh-1"})
    assert r.status_code == 401 and r.json["reauth"]
    assert owner.post("/api/auth/reauth", json={"password": "wrong password"}).status_code == 401
    assert owner.post("/api/auth/reauth", json={"password": PW}).status_code == 200
    r = owner.post(f"/api/admin/users/{uid}/credits", json={"action": "add", "amount": 5, "reason": "x", "op_id": "op-fresh-1"})
    assert r.status_code == 200 and r.json["new"] == 5


def test_csrf_required(cust):
    r = cust.c.post("/api/orders", json={"package": "STARTER"})  # no header
    assert r.status_code == 403


# ------------------------------------------------------------------ test 9: set vs add vs reset

def test_9_set_add_reset_with_audit(app, owner, cust):
    uid = cust.me()["id"]
    url = f"/api/admin/users/{uid}/credits"
    assert owner.post(url, json={"action": "set", "amount": 12, "reason": "setup", "op_id": "op-a-0001"}).json["new"] == 12
    assert owner.post(url, json={"action": "set", "amount": 50, "preview": True}).json == {"old": 12, "new": 50}
    assert owner.post(url, json={"action": "set", "amount": 50, "reason": "set test", "op_id": "op-a-0002"}).json["new"] == 50
    owner.post(url, json={"action": "set", "amount": 12, "reason": "back", "op_id": "op-a-0003"})
    assert owner.post(url, json={"action": "add", "amount": 50, "preview": True}).json == {"old": 12, "new": 62}
    assert owner.post(url, json={"action": "add", "amount": 50, "reason": "add test", "op_id": "op-a-0004"}).json["new"] == 62
    # replaying the same operation id does not add twice
    assert owner.post(url, json={"action": "add", "amount": 50, "reason": "add test", "op_id": "op-a-0004"}).status_code == 409
    assert cust.me()["credits"] == 62
    assert owner.post(url, json={"action": "reset", "reason": "reset test", "op_id": "op-a-0005"}).json["new"] == 0
    assert owner.post(url, json={"action": "add", "amount": -5, "reason": "x", "op_id": "op-a-0006"}).status_code == 409
    adj = owner.get("/api/admin/adjustments").json["adjustments"]
    acts = [(a["action"], a["old"], a["new"], a["reason"], a["actor"], a["user"]) for a in reversed(adj)]
    assert ("set", "12", "50", "set test", "owner", "alice") in acts
    assert ("add", "12", "62", "add test", "owner", "alice") in acts
    assert ("reset", "62", "0", "reset test", "owner", "alice") in acts


# ------------------------------------------------------------------ test 10: Unlimited, referrals, transfers, races

def test_10_unlimited_early_renewal_and_expiry(app, owner, cust):
    buy(cust, owner, "STARTER")
    buy(cust, owner, "UNLIMITED")
    from datetime import datetime
    u1 = datetime.fromisoformat(cust.me()["unlimited_until"])
    assert timedelta(days=29, hours=23) < u1 - now() <= timedelta(days=30)
    buy(cust, owner, "UNLIMITED")  # early renewal: extends from the later expiry, keeps unused days
    u2 = datetime.fromisoformat(cust.me()["unlimited_until"])
    assert abs((u2 - u1) - timedelta(days=30)) < timedelta(seconds=5)
    assert cust.me()["credits"] == 10  # Unlimited leaves credits untouched
    do_scan(cust, LONG)
    assert cust.me()["credits"] == 10
    with app.app_context():  # expire it
        u = User.query.filter_by(username="alice").first()
        u.unlimited_until = now() - timedelta(seconds=1)
        db.session.commit()
    me = cust.me()
    assert me["unlimited_active"] is False and me["credits"] == 10  # expiry preserves credits
    assert do_scan(cust, LONG)["credits_used"] == 1 and cust.me()["credits"] == 9


def test_10_referral_awards_once_on_first_paid_purchase(app, owner):
    ref = Client(app)
    code = ref.register("referrer")["ref_code"]
    ref.post(f"/api/ref/{code}/click")
    b = Client(app)
    b.register("buyer", ref=code)
    c = Client(app)
    c.register("rejected", ref=code)
    assert ref.me()["credits"] == 0                                    # signup: no reward
    o = buy(c, owner, approve=False)
    owner.post(f"/api/admin/orders/{o['id']}/reject", json={"note": "no funds"})
    assert ref.me()["credits"] == 0                                    # pending/rejected: no reward
    buy(b, owner, "UNLIMITED")                                         # first paid purchase (Unlimited counts)
    assert ref.me()["credits"] == 5
    buy(b, owner, "STARTER")                                           # repeat purchase: no second award
    assert ref.me()["credits"] == 5
    owner.post(f"/api/admin/users/{b.me()['id']}/credits", json={"action": "add", "amount": 3, "reason": "gift", "op_id": "gift-0001"})
    assert ref.me()["credits"] == 5                                    # admin gift: no award
    r = ref.get("/api/referrals").json
    assert r["successful"] == 1 and r["credits_earned"] == 5 and r["signups"] == 2
    a = owner.get("/api/admin/referrals").json
    assert a["clicks"] == 1 and a["rewards"] == 1 and a["top"][0]["username"] == "referrer"
    assert any("Referral reward" in n["text"] for n in ref.get("/api/notifications").json["notifications"])


def test_10_one_transfer_cannot_approve_two_orders(app, owner, cust):
    o1 = buy(cust, owner, approve=False)
    o2 = buy(cust, owner, approve=False)
    assert owner.post(f"/api/admin/orders/{o1['id']}/approve", json={"bank_txn_ref": "FNB123456"}).status_code == 200
    r = owner.post(f"/api/admin/orders/{o2['id']}/approve", json={"bank_txn_ref": "fnb123456"})
    assert r.status_code == 409 and "already approved another order" in r.json["error"]
    assert cust.me()["credits"] == 10
    assert cust.get(f"/api/orders/{o2['id']}").json["order"]["status"] == "PENDING"


def test_10_concurrent_charges_cannot_go_negative(app, owner, cust):
    uid = cust.me()["id"]
    owner.post(f"/api/admin/users/{uid}/credits", json={"action": "set", "amount": 3, "reason": "x", "op_id": "race-set-1"})
    results = []

    def charge(i):
        with app.app_context():
            try:
                money.change_credits(uid, -1, "scan", f"race:{i}")
                db.session.commit()
                results.append("ok")
            except money.Refused:
                db.session.rollback()
                results.append("refused")

    ts = [threading.Thread(target=charge, args=(i,)) for i in range(12)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 3 and results.count("refused") == 9
    assert cust.me()["credits"] == 0


def test_10_concurrent_approvals_grant_once(app, owner, cust):
    o = buy(cust, owner, approve=False)
    with app.app_context():
        owner_user = User.query.filter_by(username="owner").first()
    out = []

    def approve(i):
        with app.app_context():
            try:
                money.approve_order(o["id"], db.session.get(User, owner_user.id), f"BANK{i:04d}")
                db.session.commit()
                out.append("ok")
            except money.Refused:
                db.session.rollback()
                out.append("refused")

    ts = [threading.Thread(target=approve, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert out.count("ok") == 1 and cust.me()["credits"] == 10


# ------------------------------------------------------------------ test 11: privacy between customers

def test_11_customer_a_cannot_open_customer_b_records(app, owner, cust):
    b = Client(app)
    b.register("bob")
    buy(b, owner)
    s = do_scan(b, LONG)
    o = b.get("/api/orders").json["orders"][0]
    for path in (f"/api/scans/{s['id']}", f"/api/uploads/{s['upload_id']}/image", f"/api/orders/{o['id']}",
                 f"/api/proofs/{o['proof_id']}"):
        assert b.get(path).status_code == 200, path
        assert cust.get(path).status_code == 404, path
    assert cust.post(f"/api/scans/{s['id']}/retry").status_code == 404
    up = cust.post("/api/scans", json={"upload_id": s["upload_id"], "market": "EURUSD", "timeframe": "15M"})
    assert up.status_code == 404
    anon = Client(app)
    assert anon.get(f"/api/scans/{s['id']}").status_code == 401


def test_logout_and_password_reset(app, owner, cust):
    r = cust.post("/api/auth/forgot", json={"email": "alice@example.test"})
    link = r.json["demo_reset_link"]  # demo mode only
    token = link.split("reset=")[1]
    assert cust.post("/api/auth/reset", json={"token": token, "password": "a brand new password"}).status_code == 200
    assert cust.post("/api/auth/reset", json={"token": token, "password": "another new password"}).status_code == 400
    assert cust.me() is None  # old session invalidated by the reset
    cust.login("alice", "a brand new password")
    cust.post("/api/auth/logout")
    cust.refresh()
    assert cust.me() is None and cust.get("/api/history").status_code == 401
