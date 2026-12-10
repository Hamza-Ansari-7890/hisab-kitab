from collections import defaultdict
from decimal import Decimal

from db import get_group_settlement_data
from services.settlement_math import CENT, simplify_balances

ZERO = Decimal("0.00")


def _money(value):
    return Decimal(value or 0).quantize(CENT)


def _format_settlement_summary(data, current_user_id):
    members = []
    net_balances = {}
    member_names = {}
    member_statuses = {}
    for member in data["members"]:
        member_id = member["id"]
        total_paid = _money(data["paid"].get(member_id, ZERO))
        total_share = _money(data["owed"].get(member_id, ZERO))
        net_balance = _money(total_paid - total_share)
        net_balances[member_id] = net_balance
        member_names[member_id] = member["full_name"]
        member_statuses[member_id] = bool(member["is_member"])
        if net_balance > 0:
            balance_status = "gets_back"
        elif net_balance < 0:
            balance_status = "owes"
        else:
            balance_status = "settled"
        members.append(
            {
                "id": member_id,
                "full_name": member["full_name"],
                "is_member": bool(member["is_member"]),
                "total_paid": total_paid,
                "total_share": total_share,
                "net_balance": net_balance,
                "status": balance_status,
            }
        )

    transfers = simplify_balances(net_balances)
    for transfer in transfers:
        transfer["payer_name"] = member_names[transfer["payer_id"]]
        transfer["payee_name"] = member_names[transfer["payee_id"]]
        transfer["payer_is_member"] = member_statuses[transfer["payer_id"]]
        transfer["payee_is_member"] = member_statuses[transfer["payee_id"]]

    return {
        "total_splits": data["total_splits"],
        "total_spend": _money(data["total_spend"]),
        "members": members,
        "transfers": transfers,
        "you_pay": [
            transfer for transfer in transfers if transfer["payer_id"] == current_user_id
        ],
        "to_receive": [
            transfer for transfer in transfers if transfer["payee_id"] == current_user_id
        ],
        "recent_settlements": data["recent_settlements"],
    }


def build_settlement_summary(group_id, current_user_id):
    data = get_group_settlement_data(group_id, current_user_id)
    if data is None:
        return None
    return _format_settlement_summary(data, current_user_id)


def build_group_page_settlement_summary(group_page_data, current_user_id):
    active_members = {
        member["id"]: member["full_name"] for member in group_page_data["members"]
    }
    member_names = dict(active_members)
    paid = defaultdict(lambda: ZERO)
    owed = defaultdict(lambda: ZERO)
    total_spend = ZERO

    for split in group_page_data["splits"]:
        total_amount = _money(split["total_amount"])
        paid[split["created_by"]] += total_amount
        member_names[split["created_by"]] = split["creator_name"]
        total_spend += total_amount
        for share in split["shares"]:
            owed[share["user_id"]] += _money(share["share_amount"])
            member_names[share["user_id"]] = share["full_name"]

    for settlement in group_page_data["settlements"]:
        amount = _money(settlement["amount"])
        paid[settlement["payer_id"]] += amount
        owed[settlement["payee_id"]] += amount
        member_names[settlement["payer_id"]] = settlement["payer_name"]
        member_names[settlement["payee_id"]] = settlement["payee_name"]

    member_ids = set(member_names)
    normalized_data = {
        "members": [
            {
                "id": member_id,
                "full_name": member_names[member_id],
                "is_member": member_id in active_members,
            }
            for member_id in sorted(member_ids, key=lambda value: member_names[value].lower())
        ],
        "paid": paid,
        "owed": owed,
        "total_splits": len(group_page_data["splits"]),
        "total_spend": total_spend,
        "recent_settlements": group_page_data["settlements"][:10],
    }
    return _format_settlement_summary(normalized_data, current_user_id)
