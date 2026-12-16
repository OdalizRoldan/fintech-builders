"""GET /wallet -> saldos, valor total y resumen del mes."""
from datetime import datetime, timezone

from wallet_core import ledger
from wallet_core.http import api_handler, respond, user_of
from wallet_core.money import CURRENCIES, money, value_in


@api_handler
def handler(event, context):
    user = user_of(event)
    balances = ledger.get_balances(user["sub"], user["email"])
    cfg = ledger.get_rates()
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return respond(200, {
        "user": {"email": user["email"], "isAdmin": "admin" in user["groups"]},
        "balances": [{**money(balances[c], c), "name": CURRENCIES[c]["name"]} for c in CURRENCIES],
        "totalValue": {
            "USD": value_in(balances, "USD", cfg["rates"]),
            "BOB": value_in(balances, "BOB", cfg["rates"]),
        },
        "month": month,
        "monthSummary": ledger.month_summary(user["sub"], month),
        "rates": cfg,
    })
