TAX_RATE = 0.08
DISCOUNTS = {"SAVE10": 10, "SAVE25": 25}


def subtotal_cents(items):
    return sum(item["price_cents"] * item["qty"] for item in items)


def apply_discount(cents, code=None):
    if code is None:
        return cents
    pct = DISCOUNTS.get(code.upper())
    if pct is None:
        raise ValueError(f"unknown discount code: {code}")
    return cents * (100 - pct) // 100


def total_cents(items, code=None):
    discounted = apply_discount(subtotal_cents(items), code)
    return discounted + round(discounted * TAX_RATE)
