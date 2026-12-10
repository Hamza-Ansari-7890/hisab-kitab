from decimal import Decimal, ROUND_HALF_UP

CENT = Decimal("0.01")


def format_inr(value):
    amount = Decimal(str(value if value is not None else 0))
    if not amount.is_finite():
        raise ValueError("Currency amounts must be finite numbers.")

    rounded = amount.quantize(CENT, rounding=ROUND_HALF_UP)
    sign = "-" if rounded < 0 else ""
    whole, fraction = format(abs(rounded), ".2f").split(".")
    if len(whole) > 3:
        last_three = whole[-3:]
        prefix = whole[:-3]
        groups = []
        while prefix:
            groups.insert(0, prefix[-2:])
            prefix = prefix[:-2]
        whole = ",".join(groups + [last_three])
    return "{}₹{}.{}".format(sign, whole, fraction)
