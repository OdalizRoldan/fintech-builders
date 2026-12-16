"""POST /conversions/quote -> cotiza sin mover dinero
   POST /conversions       -> ejecuta la conversion (atomica)"""
from wallet_core import ledger
from wallet_core.http import api_handler, body_of, header, respond, route, user_of
from wallet_core.money import check_currency, parse_amount, quote


@api_handler
def handler(event, context):
    user = user_of(event)
    body = body_of(event)
    from_cur, to_cur = check_currency(body.get("from")), check_currency(body.get("to"))
    amount = parse_amount(body.get("amount"), from_cur)

    if route(event) == "POST /conversions/quote":
        cfg = ledger.get_rates()
        return respond(200, quote(amount, from_cur, to_cur, cfg["rates"], cfg["spreadBps"]))

    ledger.get_balances(user["sub"], user["email"])
    idem = (header(event, "Idempotency-Key") or "").strip()[:64] or None
    result = ledger.convert(user["sub"], from_cur, to_cur, amount, idem_key=idem)
    return respond(200 if result.get("replayed") else 201, result)
