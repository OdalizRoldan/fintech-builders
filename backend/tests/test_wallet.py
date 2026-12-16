"""Pruebas de punta a punta de la logica (DynamoDB simulado con moto)."""
import json
import os
import sys

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ["TABLE_NAME"] = "wallet-test"
os.environ["AWS_ACCESS_KEY_ID"] = "test"
os.environ["AWS_SECRET_ACCESS_KEY"] = "test"


@pytest.fixture
def app():
    with mock_aws():
        boto3.client("dynamodb").create_table(
            TableName="wallet-test", BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"},
                                  {"AttributeName": "SK", "AttributeType": "S"}],
            KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"},
                       {"AttributeName": "SK", "KeyType": "RANGE"}],
        )
        from wallet_core import ledger
        ledger._ddb = boto3.resource("dynamodb")
        ledger._table = None
        import auth_triggers, conversions, rates, transactions, wallet
        yield {"wallet": wallet, "tx": transactions, "conv": conversions, "rates": rates,
               "auth": auth_triggers}


def call(module, route, body=None, sub="u1", groups="[]", headers=None, query=None):
    event = {
        "routeKey": route,
        "headers": {k.lower(): v for k, v in (headers or {}).items()},
        "queryStringParameters": query,
        "body": json.dumps(body) if body is not None else None,
        "requestContext": {"authorizer": {"jwt": {"claims": {
            "sub": sub, "email": f"{sub}@test.com", "cognito:groups": groups}}}},
    }
    resp = module.handler(event, None)
    return resp["statusCode"], json.loads(resp["body"])


def balances(app, sub="u1"):
    _, body = call(app["wallet"], "GET /wallet", sub=sub)
    return {b["currency"]: b["amount"] for b in body["balances"]}


def test_post_confirmation_opens_wallet(app):
    app["auth"].post_confirmation({"triggerSource": "PostConfirmation_ConfirmSignUp",
                                   "request": {"userAttributes": {"sub": "u1", "email": "a@b.c"}}}, None)
    assert balances(app) == {"BOB": "0.00", "USD": "0.00", "USDT": "0.00"}


def test_income_and_expense(app):
    s, b = call(app["tx"], "POST /transactions", {"type": "income", "currency": "BOB", "amount": "1500.50", "category": "Sueldo"})
    assert s == 201 and b["transaction"]["amount"] == "1500.50"
    s, _ = call(app["tx"], "POST /transactions", {"type": "expense", "currency": "BOB", "amount": 0.5})
    assert s == 201
    assert balances(app)["BOB"] == "1500.00"
    _, w = call(app["wallet"], "GET /wallet")
    assert w["monthSummary"]["BOB"]["income"]["amount"] == "1500.50"
    assert w["monthSummary"]["BOB"]["expense"]["amount"] == "0.50"


def test_insufficient_funds_is_atomic(app):
    call(app["tx"], "POST /transactions", {"type": "income", "currency": "USD", "amount": "10"})
    s, b = call(app["tx"], "POST /transactions", {"type": "expense", "currency": "USD", "amount": "10.01"})
    assert s == 409 and b["error"] == "INSUFFICIENT_FUNDS"
    assert balances(app)["USD"] == "10.00"
    _, h = call(app["tx"], "GET /transactions")
    assert len(h["items"]) == 1  # el gasto fallido no dejo rastro


@pytest.mark.parametrize("amount", ["-5", "0", "1.234", "abc", None, True, "1e12"])
def test_rejects_bad_amounts(app, amount):
    s, b = call(app["tx"], "POST /transactions", {"type": "income", "currency": "BOB", "amount": amount})
    assert s == 400, b


def test_rejects_bad_currency_and_type(app):
    assert call(app["tx"], "POST /transactions", {"type": "income", "currency": "EUR", "amount": "1"})[0] == 400
    assert call(app["tx"], "POST /transactions", {"type": "gift", "currency": "BOB", "amount": "1"})[0] == 400


def test_idempotency(app):
    h = {"Idempotency-Key": "abc-123"}
    body = {"type": "income", "currency": "USDT", "amount": "50"}
    s1, b1 = call(app["tx"], "POST /transactions", body, headers=h)
    s2, b2 = call(app["tx"], "POST /transactions", body, headers=h)
    assert (s1, s2) == (201, 200) and b2["replayed"] is True
    assert b1["transaction"]["id"] == b2["transaction"]["id"]
    assert balances(app)["USDT"] == "50.00"
    s3, b3 = call(app["tx"], "POST /transactions", {**body, "amount": "60"}, headers=h)
    assert s3 == 422


def test_conversion(app):
    call(app["tx"], "POST /transactions", {"type": "income", "currency": "BOB", "amount": "696"})
    s, q = call(app["conv"], "POST /conversions/quote", {"from": "BOB", "to": "USD", "amount": "696"})
    assert s == 200
    # 696 Bs / 6.96 = 100 USD, menos 0.50% = 99.50
    assert q["to"]["amount"] == "99.50" and q["fee"]["amount"] == "0.50"
    s, c = call(app["conv"], "POST /conversions", {"from": "BOB", "to": "USD", "amount": "696"})
    assert s == 201
    assert balances(app) == {"BOB": "0.00", "USD": "99.50", "USDT": "0.00"}
    s, c = call(app["conv"], "POST /conversions", {"from": "BOB", "to": "USD", "amount": "1"})
    assert s == 409


def test_rates_admin_only(app):
    new = {"rates": {"BOB": "9.50", "USDT": "1.01"}, "spreadBps": 100}
    assert call(app["rates"], "PUT /rates", new)[0] == 403
    s, b = call(app["rates"], "PUT /rates", new, groups="[admin]")
    assert s == 200 and b["rates"]["BOB"] == "9.50"
    _, q = call(app["conv"], "POST /conversions/quote", {"from": "USD", "to": "BOB", "amount": "100"})
    assert q["to"]["amount"] == "940.50"  # 950 - 1%
    assert call(app["rates"], "PUT /rates", {"rates": {"BOB": "-1", "USDT": "1"}}, groups="[admin]")[0] == 400


def test_history_order_pagination_and_isolation(app):
    for i in range(5):
        call(app["tx"], "POST /transactions", {"type": "income", "currency": "BOB", "amount": str(i + 1)})
    call(app["tx"], "POST /transactions", {"type": "income", "currency": "BOB", "amount": "99"}, sub="u2")
    _, p1 = call(app["tx"], "GET /transactions", query={"limit": "3"})
    assert [t["amount"] for t in p1["items"]] == ["5.00", "4.00", "3.00"]
    _, p2 = call(app["tx"], "GET /transactions", query={"limit": "3", "cursor": p1["nextCursor"]})
    assert [t["amount"] for t in p2["items"]] == ["2.00", "1.00"]
    assert balances(app, "u2")["BOB"] == "99.00"
