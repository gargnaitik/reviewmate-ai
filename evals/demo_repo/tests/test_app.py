import pytest

from app import auth, cache, db, files, orders, pricing, users


@pytest.fixture
def conn():
    c = db.connect()
    db.init_schema(c)
    return c


def test_users(conn):
    uid = users.create_user(conn, "Ada@Example.com", "Ada")
    assert users.get_user(conn, uid)["email"] == "ada@example.com"
    assert users.find_by_email(conn, "ADA@example.com")["id"] == uid
    assert users.get_user(conn, 999) is None


def test_pricing():
    items = [{"price_cents": 1000, "qty": 2}, {"price_cents": 500, "qty": 1}]
    assert pricing.subtotal_cents(items) == 2500
    assert pricing.apply_discount(2500, "save10") == 2250
    assert pricing.total_cents(items, "SAVE10") == 2250 + 180
    with pytest.raises(ValueError):
        pricing.apply_discount(100, "BOGUS")


def test_orders(conn):
    uid = users.create_user(conn, "a@x.com", "A")
    other = users.create_user(conn, "b@x.com", "B")
    ids = [orders.place_order(conn, uid, [{"price_cents": 100, "qty": 1}]) for _ in range(3)]
    assert [o["id"] for o in orders.list_orders(conn, uid, page=1, page_size=2)] == ids[:2]
    assert [o["id"] for o in orders.list_orders(conn, uid, page=2, page_size=2)] == ids[2:]
    assert orders.cancel_order(conn, ids[0], other) is False
    assert orders.cancel_order(conn, ids[0], uid) is True
    with pytest.raises(ValueError):
        orders.place_order(conn, uid, [])


def test_cache():
    c = cache.TTLCache(ttl_s=60, max_items=2)
    c.set("a", 1)
    c.set("b", 2)
    assert c.get("a") == 1
    c.set("c", 3)
    assert c.get("a") is None and c.get("c") == 3


def test_files(tmp_path, monkeypatch):
    monkeypatch.setattr(files, "UPLOAD_DIR", tmp_path)
    p = files.save_upload("report.txt", b"one\ntwo")
    assert files.read_report(p) == ["one", "two"]
    with pytest.raises(ValueError):
        files.save_upload("../escape.txt", b"x")


def test_auth():
    stored = auth.hash_password("hunter2")
    assert auth.verify_password("hunter2", stored)
    assert not auth.verify_password("wrong", stored)
