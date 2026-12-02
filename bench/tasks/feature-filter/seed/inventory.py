"""Player inventory."""

ITEMS = [
    {"name": "Medkit", "category": "Healing", "qty": 2},
    {"name": "Rifle Ammo", "category": "Ammo", "qty": 120},
    {"name": "Bandage", "category": "Healing", "qty": 5},
    {"name": "Pistol Ammo", "category": "Ammo", "qty": 45},
    {"name": "Grenade", "category": "Throwable", "qty": 1},
]


def list_items(items=ITEMS):
    """Items with a positive quantity, sorted by name."""
    return sorted((item for item in items if item["qty"] > 0), key=lambda item: item["name"])
