from app.db import transaction
from app.pricing import total_cents


def place_order(conn, user_id, items, code=None):
    if not items:
        raise ValueError("an order needs at least one item")
    total = total_cents(items, code)
    with transaction(conn):
        cur = conn.execute("INSERT INTO orders (user_id, total_cents) VALUES (?, ?)", (user_id, total))
    return cur.lastrowid


def list_orders(conn, user_id, page=1, page_size=20):
    offset = (page - 1) * page_size
    rows = conn.execute(
        "SELECT id, total_cents, status FROM orders WHERE user_id = ? ORDER BY id LIMIT ? OFFSET ?",
        (user_id, page_size, offset),
    ).fetchall()
    return [dict(r) for r in rows]


def cancel_order(conn, order_id, user_id):
    with transaction(conn):
        cur = conn.execute(
            "UPDATE orders SET status = 'cancelled' WHERE id = ? AND user_id = ? AND status = 'open'",
            (order_id, user_id),
        )
    return cur.rowcount == 1
