"""Old export kept for the accounting tool. Its format is read by another program: do not change it."""


def legacy_line(name, amount):
    if amount < 0:
        money = "-" + f"{-amount:,.0f}".replace(",", ".") + " ₫"
    else:
        money = f"{amount:,.0f}".replace(",", ".") + " ₫"
    return name + ";" + money
