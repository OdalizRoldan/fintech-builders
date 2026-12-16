"""POST /transactions -> registra ingreso o gasto
   GET  /transactions -> historial paginado (mas reciente primero)"""
from wallet_core import ledger
from wallet_core.http import ApiError, api_handler, body_of, header, respond, route, user_of
from wallet_core.money import check_currency, parse_amount

TYPES = {"income": "INCOME", "expense": "EXPENSE"}


def _text(value, field, max_len):
    value = str(value or "").strip()
    if len(value) > max_len:
        raise ApiError(400, "VALIDATION_ERROR", f"'{field}' admite como maximo {max_len} caracteres")
    return value


@api_handler
def handler(event, context):
    user = user_of(event)
    ledger.get_balances(user["sub"], user["email"])  # asegura que la billetera existe

    if route(event) == "POST /transactions":
        body = body_of(event)
        tx_type = TYPES.get(str(body.get("type", "")).lower())
        if not tx_type:
            raise ApiError(400, "VALIDATION_ERROR", "'type' debe ser 'income' o 'expense'")
        cur = check_currency(body.get("currency"))
        amount = parse_amount(body.get("amount"), cur)
        result = ledger.record_movement(
            user["sub"], tx_type, cur, amount,
            category=_text(body.get("category"), "category", 40) or "General",
            note=_text(body.get("note"), "note", 140),
            idem_key=_text(header(event, "Idempotency-Key"), "Idempotency-Key", 64) or None,
        )
        return respond(200 if result.get("replayed") else 201, result)

    params = event.get("queryStringParameters") or {}
    try:
        limit = min(max(int(params.get("limit", 20)), 1), 100)
    except ValueError:
        raise ApiError(400, "VALIDATION_ERROR", "'limit' debe ser un numero")
    currency = check_currency(params["currency"]) if params.get("currency") else None
    return respond(200, ledger.list_transactions(user["sub"], limit, params.get("cursor"), currency))
