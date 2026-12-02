"""Text lines for the shop report."""


def format_money(amount):
    sign = "-" if amount < 0 else ""
    return sign + f"{abs(amount):,.0f}".replace(",", ".") + " ₫"


def invoice_line(name, amount):
    return f"{name}: {format_money(amount)}"


def summary_line(total, count):
    return f"{count} hóa đơn, tổng {format_money(total)}"
