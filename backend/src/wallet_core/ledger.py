"""El libro contable: todas las operaciones sobre DynamoDB.

Modelo (single-table):
  PK=USER#<sub>  SK=PROFILE                 -> email, createdAt
  PK=USER#<sub>  SK=BALANCE#<CUR>           -> amount (entero, centavos)
  PK=USER#<sub>  SK=TX#<fecha ISO>#<id>     -> un movimiento (ordenados por fecha!)
  PK=USER#<sub>  SK=IDEMP#<llave>           -> respuesta guardada, expira en 24 h
  PK=CONFIG      SK=RATES                   -> tasas de cambio y comision

Toda operacion que mueve dinero usa TransactWriteItems: o se aplica TODO
(saldo + registro del movimiento) o NADA.
"""
import base64
import hashlib
import json
import os
import time
import uuid
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from .http import ApiError
from .money import CURRENCIES, DEFAULT_RATES, money, quote, validate_rates

_ddb = boto3.resource("dynamodb")
_table = None


def table():
    global _table
    if _table is None:
        _table = _ddb.Table(os.environ["TABLE_NAME"])
    return _table


def _client():
    return table().meta.client


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def user_pk(sub: str) -> str:
    return f"USER#{sub}"


# --- Billetera -------------------------------------------------------------

def open_wallet(sub: str, email: str) -> None:
    """Crea perfil y saldos en 0. Idempotente: si ya existen, no toca nada."""
    ts = now_iso()
    items = [{"PK": user_pk(sub), "SK": "PROFILE", "email": email, "createdAt": ts}]
    items += [
        {"PK": user_pk(sub), "SK": f"BALANCE#{cur}", "currency": cur, "amount": 0, "updatedAt": ts}
        for cur in CURRENCIES
    ]
    for item in items:
        try:
            table().put_item(Item=item, ConditionExpression="attribute_not_exists(PK)")
        except ClientError as e:
            if e.response["Error"]["Code"] != "ConditionalCheckFailedException":
                raise


def get_balances(sub: str, email: str = "") -> dict:
    resp = table().query(
        KeyConditionExpression=Key("PK").eq(user_pk(sub)) & Key("SK").begins_with("BALANCE#"),
        ConsistentRead=True,
    )
    balances = {i["currency"]: int(i["amount"]) for i in resp["Items"]}
    if len(balances) < len(CURRENCIES):  # red de seguridad si el trigger fallo
        open_wallet(sub, email)
        for cur in CURRENCIES:
            balances.setdefault(cur, 0)
    return {cur: balances[cur] for cur in CURRENCIES}


def month_summary(sub: str, month: str) -> dict:
    """Ingresos y gastos del mes. Gracias a SK=TX#<fecha ISO>, 'todo diciembre'
    es una sola consulta por prefijo: begins_with('TX#2026-12')."""
    summary = {cur: {"income": 0, "expense": 0} for cur in CURRENCIES}
    kwargs = {"KeyConditionExpression": Key("PK").eq(user_pk(sub)) & Key("SK").begins_with(f"TX#{month}")}
    while True:
        resp = table().query(**kwargs)
        for tx in resp["Items"]:
            if tx["type"] in ("INCOME", "EXPENSE"):
                summary[tx["currency"]][tx["type"].lower()] += int(tx["amount"])
        if "LastEvaluatedKey" not in resp:
            break
        kwargs["ExclusiveStartKey"] = resp["LastEvaluatedKey"]
    return {
        cur: {"income": money(v["income"], cur), "expense": money(v["expense"], cur),
              "net": money(v["income"] - v["expense"], cur)}
        for cur, v in summary.items()
    }


# --- Tasas -----------------------------------------------------------------

def get_rates() -> dict:
    item = table().get_item(Key={"PK": "CONFIG", "SK": "RATES"}).get("Item")
    if not item:
        return {**DEFAULT_RATES, "updatedAt": None, "source": "default"}
    return {"rates": dict(item["rates"]), "spreadBps": int(item["spreadBps"]),
            "updatedAt": item.get("updatedAt"), "source": "config"}


def put_rates(rates: dict, spread_bps, updated_by: str) -> dict:
    clean, spread = validate_rates(rates, spread_bps)
    item = {"PK": "CONFIG", "SK": "RATES", "rates": clean, "spreadBps": spread,
            "updatedAt": now_iso(), "updatedBy": updated_by}
    table().put_item(Item=item)
    return {"rates": clean, "spreadBps": spread, "updatedAt": item["updatedAt"], "source": "config"}


# --- Movimientos -----------------------------------------------------------

def _new_tx_id() -> str:
    # prefijo de tiempo + aleatorio: ordenable y sin colisiones
    return f"{time.time_ns():016x}{uuid.uuid4().hex[:6]}"


def _request_hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()


def _idempotency_put(sub: str, key: str, payload: dict, result: dict) -> dict:
    return {"Put": {
        "TableName": table().name,
        "Item": {"PK": user_pk(sub), "SK": f"IDEMP#{key}", "requestHash": _request_hash(payload),
                 "result": json.dumps(result), "expiresAt": int(time.time()) + 24 * 3600},
        "ConditionExpression": "attribute_not_exists(PK)",
    }}


def _replay(sub: str, key: str, payload: dict) -> dict:
    item = table().get_item(Key={"PK": user_pk(sub), "SK": f"IDEMP#{key}"}, ConsistentRead=True).get("Item")
    if not item:
        raise ApiError(409, "CONFLICT", "Operacion concurrente, reintenta")
    if item["requestHash"] != _request_hash(payload):
        raise ApiError(422, "IDEMPOTENCY_KEY_REUSED",
                       "Esa Idempotency-Key ya se uso con otros datos")
    return {**json.loads(item["result"]), "replayed": True}


def _debit(sub: str, cur: str, amount: int, ts: str) -> dict:
    return {"Update": {
        "TableName": table().name,
        "Key": {"PK": user_pk(sub), "SK": f"BALANCE#{cur}"},
        "UpdateExpression": "SET amount = amount - :a, updatedAt = :t",
        "ConditionExpression": "amount >= :a",  # nunca saldo negativo
        "ExpressionAttributeValues": {":a": amount, ":t": ts},
    }}


def _credit(sub: str, cur: str, amount: int, ts: str) -> dict:
    return {"Update": {
        "TableName": table().name,
        "Key": {"PK": user_pk(sub), "SK": f"BALANCE#{cur}"},
        "UpdateExpression": "SET amount = if_not_exists(amount, :z) + :a, currency = :c, updatedAt = :t",
        "ExpressionAttributeValues": {":a": amount, ":z": 0, ":c": cur, ":t": ts},
    }}


def _commit(sub: str, items: list, idem_key, payload: dict, result: dict, debit_index=None) -> dict:
    """Ejecuta la transaccion atomica y traduce los fallos a errores de negocio."""
    if idem_key:
        items = [_idempotency_put(sub, idem_key, payload, result)] + items
        if debit_index is not None:
            debit_index += 1
    try:
        _client().transact_write_items(TransactItems=items)
    except ClientError as e:
        if e.response["Error"]["Code"] != "TransactionCanceledException":
            raise
        reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
        if idem_key and reasons and reasons[0] == "ConditionalCheckFailed":
            return _replay(sub, idem_key, payload)
        if debit_index is not None and len(reasons) > debit_index and reasons[debit_index] == "ConditionalCheckFailed":
            raise ApiError(409, "INSUFFICIENT_FUNDS", "Saldo insuficiente")
        raise ApiError(409, "CONFLICT", "La operacion no se pudo completar, reintenta")
    return result


def _public_tx(item: dict) -> dict:
    tx = {"id": item["id"], "type": item["type"], "createdAt": item["createdAt"],
          **money(int(item["amount"]), item["currency"]),
          "category": item.get("category"), "note": item.get("note")}
    if item["type"] == "CONVERSION":
        tx["to"] = money(int(item["toAmount"]), item["toCurrency"])
        tx["fee"] = money(int(item["fee"]), item["toCurrency"])
        tx["rate"] = item["rate"]
    return tx


def record_movement(sub: str, tx_type: str, cur: str, amount: int,
                    category: str, note: str, idem_key=None) -> dict:
    ts, tx_id = now_iso(), _new_tx_id()
    item = {"PK": user_pk(sub), "SK": f"TX#{ts}#{tx_id}", "id": tx_id, "type": tx_type,
            "currency": cur, "amount": amount, "category": category, "note": note, "createdAt": ts}
    balance_op = _debit(sub, cur, amount, ts) if tx_type == "EXPENSE" else _credit(sub, cur, amount, ts)
    payload = {"type": tx_type, "currency": cur, "amount": amount, "category": category, "note": note}
    items = [balance_op, {"Put": {"TableName": table().name, "Item": item}}]
    result = {"transaction": _public_tx(item)}
    return _commit(sub, items, idem_key, payload, result,
                   debit_index=0 if tx_type == "EXPENSE" else None)


def convert(sub: str, from_cur: str, to_cur: str, amount: int, idem_key=None) -> dict:
    cfg = get_rates()
    q = quote(amount, from_cur, to_cur, cfg["rates"], cfg["spreadBps"])
    ts, tx_id = now_iso(), _new_tx_id()
    item = {"PK": user_pk(sub), "SK": f"TX#{ts}#{tx_id}", "id": tx_id, "type": "CONVERSION",
            "currency": from_cur, "amount": amount, "toCurrency": to_cur,
            "toAmount": q["to"]["amountMinor"], "fee": q["fee"]["amountMinor"], "rate": q["rate"],
            "category": "Conversion", "note": f"{from_cur} -> {to_cur}", "createdAt": ts}
    items = [
        _debit(sub, from_cur, amount, ts),
        _credit(sub, to_cur, q["to"]["amountMinor"], ts),
        {"Put": {"TableName": table().name, "Item": item}},
    ]
    payload = {"from": from_cur, "to": to_cur, "amount": amount}
    return _commit(sub, items, idem_key, payload, {"transaction": _public_tx(item), "quote": q},
                   debit_index=0)


def list_transactions(sub: str, limit: int = 20, cursor=None, currency=None) -> dict:
    kwargs = {
        "KeyConditionExpression": Key("PK").eq(user_pk(sub)) & Key("SK").begins_with("TX#"),
        "ScanIndexForward": False,  # mas recientes primero
        "Limit": limit,
    }
    if currency:
        kwargs["FilterExpression"] = Attr("currency").eq(currency) | Attr("toCurrency").eq(currency)
    if cursor:
        try:
            kwargs["ExclusiveStartKey"] = json.loads(base64.urlsafe_b64decode(cursor.encode()))
        except ValueError:
            raise ApiError(400, "INVALID_CURSOR", "Cursor invalido")
        if kwargs["ExclusiveStartKey"].get("PK") != user_pk(sub):
            raise ApiError(400, "INVALID_CURSOR", "Cursor invalido")
    resp = table().query(**kwargs)
    next_cursor = None
    if "LastEvaluatedKey" in resp:
        next_cursor = base64.urlsafe_b64encode(json.dumps(resp["LastEvaluatedKey"]).encode()).decode()
    return {"items": [_public_tx(i) for i in resp["Items"]], "nextCursor": next_cursor}
