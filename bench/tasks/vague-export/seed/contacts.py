"""Address book."""

CONTACTS = [
    {"name": "Nguyễn Văn An", "phone": "0901 234 567", "email": "an@example.invalid", "group": "Bạn bè"},
    {"name": "Trần Thị Bình", "phone": "0912 345 678", "email": "binh@example.invalid", "group": "Công ty"},
    {"name": "Lê Minh, Châu", "phone": "0987 654 321", "email": "", "group": "Gia đình"},
]


def find(name, contacts=CONTACTS):
    """Contacts whose name contains ``name``, ignoring case."""
    needle = name.casefold()
    return [contact for contact in contacts if needle in contact["name"].casefold()]
