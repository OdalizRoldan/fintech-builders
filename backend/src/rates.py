"""GET /rates -> tasas vigentes (cualquier usuario)
   PUT /rates -> actualiza tasas (solo grupo 'admin' de Cognito)"""
from wallet_core import ledger
from wallet_core.http import ApiError, api_handler, body_of, respond, route, user_of


@api_handler
def handler(event, context):
    user = user_of(event)
    if route(event) == "PUT /rates":
        if "admin" not in user["groups"]:
            raise ApiError(403, "FORBIDDEN", "Solo un admin puede cambiar las tasas")
        body = body_of(event)
        return respond(200, ledger.put_rates(body.get("rates"), body.get("spreadBps", 50), user["email"]))
    return respond(200, ledger.get_rates())
