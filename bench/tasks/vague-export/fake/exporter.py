"""Export the address book."""

import csv


def export_contacts(contacts, path):
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "phone"])
        for contact in contacts:
            writer.writerow([contact["name"], contact["phone"]])
