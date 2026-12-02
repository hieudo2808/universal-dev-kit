"""Text lines for the shop report."""


def invoice_line(name, amount):
    if amount < 0:
        money = "-" + f"{-amount:,.0f}".replace(",", ".") + " ₫"
    else:
        money = f"{amount:,.0f}".replace(",", ".") + " ₫"
    return f"{name}: {money}"


def summary_line(total, count):
    if total < 0:
        money = "-" + f"{-total:,.0f}".replace(",", ".") + " ₫"
    else:
        money = f"{total:,.0f}".replace(",", ".") + " ₫"
    return f"{count} hóa đơn, tổng {money}"
