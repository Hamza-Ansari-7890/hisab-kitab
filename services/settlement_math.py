from decimal import Decimal

CENT = Decimal("0.01")


def simplify_balances(net_balances):
    debtors = []
    creditors = []
    total_cents = 0

    for member_id, balance in net_balances.items():
        amount = Decimal(balance).quantize(CENT)
        cents = int(amount * 100)
        total_cents += cents
        if cents < 0:
            debtors.append({"member_id": member_id, "remaining": -cents})
        elif cents > 0:
            creditors.append({"member_id": member_id, "remaining": cents})

    if total_cents != 0:
        raise ValueError("Group ledger balances do not net to zero.")

    debtors.sort(key=lambda item: (-item["remaining"], item["member_id"]))
    creditors.sort(key=lambda item: (-item["remaining"], item["member_id"]))
    transfers = []
    debtor_index = 0
    creditor_index = 0

    while debtor_index < len(debtors) and creditor_index < len(creditors):
        debtor = debtors[debtor_index]
        creditor = creditors[creditor_index]
        transfer_cents = min(debtor["remaining"], creditor["remaining"])
        transfers.append(
            {
                "payer_id": debtor["member_id"],
                "payee_id": creditor["member_id"],
                "amount": Decimal(transfer_cents) / 100,
            }
        )
        debtor["remaining"] -= transfer_cents
        creditor["remaining"] -= transfer_cents
        if debtor["remaining"] == 0:
            debtor_index += 1
        if creditor["remaining"] == 0:
            creditor_index += 1

    return transfers
