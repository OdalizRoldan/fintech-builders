"""Utilidades HTTP compartidas por todas las Lambdas del API."""
import base64
import functools
import json
import logging
from decimal import Decimal

from .money import MoneyError

log = logging.getLogger()
log.setLevel(logging.INFO)


class ApiError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _default(o):
    if isinstance(o, Decimal):
        return int(o) if o == o.to_integral_value() else str(o)
    raise TypeError(f"No serializable: {type(o)}")


def respond(status: int, body) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, default=_default, ensure_ascii=False),
    }


def body_of(event) -> dict:
    raw = event.get("body") or "{}"
    if event.get("isBase64Encoded"):
        raw = base64.b64decode(raw).decode()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise ApiError(400, "INVALID_JSON", "El cuerpo debe ser JSON valido")
    if not isinstance(data, dict):
        raise ApiError(400, "INVALID_JSON", "El cuerpo debe ser un objeto JSON")
    return data


def user_of(event) -> dict:
    """La identidad la pone API Gateway tras validar el JWT de Cognito.
    La Lambda nunca confia en un userId que venga en el body."""
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    sub = claims.get("sub")
    if not sub:
        raise ApiError(401, "UNAUTHORIZED", "Token invalido")
    groups = claims.get("cognito:groups", [])
    if isinstance(groups, str):  # HTTP API lo entrega como "[admin otro]"
        groups = groups.strip("[]").replace(",", " ").split()
    return {"sub": sub, "email": claims.get("email", ""), "groups": groups}


def header(event, name: str):
    return (event.get("headers") or {}).get(name.lower())


def route(event) -> str:
    return event.get("routeKey", "")  # ej. "POST /transactions"


def api_handler(fn):
    """Convierte excepciones en respuestas HTTP coherentes."""
    @functools.wraps(fn)
    def wrapper(event, context):
        try:
            return fn(event, context)
        except ApiError as e:
            return respond(e.status, {"error": e.code, "message": e.message})
        except MoneyError as e:
            return respond(400, {"error": "VALIDATION_ERROR", "message": str(e)})
        except Exception:
            log.exception("Error no controlado en %s", route(event))
            return respond(500, {"error": "INTERNAL_ERROR", "message": "Error interno"})
    return wrapper
