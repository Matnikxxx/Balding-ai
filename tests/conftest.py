import io

import pytest
from PIL import Image
from werkzeug.security import generate_password_hash

from balding.app import create_app
from balding.auth import new_ref_code
from balding.models import User, db

PW = "correct horse battery"


class Client:
    """Test client that behaves like the browser app: keeps the session and sends the CSRF header."""

    def __init__(self, app):
        self.app, self.c, self.csrf = app, app.test_client(), None
        self.refresh()

    def refresh(self):
        self.csrf = self.c.get("/api/me").json["csrf"]

    def get(self, path, **kw):
        return self.c.get(path, **kw)

    def post(self, path, **kw):
        kw.setdefault("headers", {})["X-CSRF-Token"] = self.csrf
        r = self.c.post(path, **kw)
        if r.is_json and isinstance(r.json, dict) and r.json.get("csrf"):
            self.csrf = r.json["csrf"]
        return r

    def login(self, login, password=PW):
        r = self.post("/api/auth/login", json={"login": login, "password": password})
        assert r.status_code == 200, r.json
        return r.json["user"]

    def register(self, username, ref=None):
        r = self.post("/api/auth/register", json={"email": f"{username}@example.test", "username": username,
                                                  "password": PW, "ref": ref})
        assert r.status_code == 201, r.json
        return r.json["user"]

    def me(self):
        return self.get("/api/me").json["user"]


def make_owner(app, username="owner"):
    with app.app_context():
        u = User(email=f"{username}@example.test", username=username, password_hash=generate_password_hash(PW),
                 is_owner=True, ref_code=new_ref_code())
        db.session.add(u)
        db.session.commit()
        return u.id


@pytest.fixture()
def app(tmp_path):
    return create_app(tmp_path / "data", run_jobs_inline=True, demo=True)


@pytest.fixture()
def owner(app):
    make_owner(app)
    c = Client(app)
    c.login("owner")
    return c


@pytest.fixture()
def client(owner):
    """Milestone A tests scan as the owner (scans cost the owner nothing)."""
    return owner


def png(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "PNG")
    return b.getvalue()


def do_scan(client, img, market="EURUSD", tf="15M", filename="chart.png", expect=202, **kw):
    r = client.post("/api/uploads", data={"image": (io.BytesIO(png(img)), filename)},
                    content_type="multipart/form-data")
    assert r.status_code == 200, r.json
    r = client.post("/api/scans", json={"upload_id": r.json["upload_id"], "market": market, "timeframe": tf, **kw})
    assert r.status_code == expect, r.json
    if expect != 202:
        return r
    s = client.get(f"/api/scans/{r.json['scan_id']}").json
    assert s["status"] in ("done", "failed")
    return s
