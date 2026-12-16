"""DESAFIO FINTECH BUILDERS - verificador automatico.

Prueba tu billetera contra el contrato del API y te da un puntaje sobre 100.
Solo usa la libreria estandar de Python (3.10+).

    python challenge/check.py --api https://xxxx.execute-api.us-east-1.amazonaws.com \
                              --client-id XXXXXXXX --region us-east-1

Crea 2 usuarios de prueba (desafio+<random>@example.com) en tu User Pool.
"""
import argparse
import json
import secrets
import sys
import urllib.error
import urllib.request
from decimal import Decimal

GREEN, RED, DIM, BOLD, END = "\033[92m", "\033[91m", "\033[2m", "\033[1m", "\033[0m"


def http(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return e.code, {"raw": raw.decode(errors="replace")}


class Wallet:
    def __init__(self, args):
        self.api, self.client_id, self.region = args.api.rstrip("/"), args.client_id, args.region

    def cognito(self, action, body):
        url = f"https://cognito-idp.{self.region}.amazonaws.com/"
        req = urllib.request.Request(url, data=json.dumps({"ClientId": self.client_id, **body}).encode(), method="POST",
                                     headers={"Content-Type": "application/x-amz-json-1.1",
                                              "X-Amz-Target": f"AWSCognitoIdentityProviderService.{action}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def new_user(self):
        email = f"desafio+{secrets.token_hex(4)}@example.com"
        password = "Desafio" + secrets.token_hex(6) + "9"
        self.cognito("SignUp", {"Username": email, "Password": password,
                                "UserAttributes": [{"Name": "email", "Value": email}]})
        auth = self.cognito("InitiateAuth", {"AuthFlow": "USER_PASSWORD_AUTH",
                                             "AuthParameters": {"USERNAME": email, "PASSWORD": password}})
        return auth["AuthenticationResult"]["IdToken"]

    def call(self, token, method, path, body=None, headers=None):
        h = {"Authorization": token} if token else {}
        return http(method, self.api + path, body, {**h, **(headers or {})})

    def balance(self, token, cur):
        _, w = self.call(token, "GET", "/wallet")
        return {b["currency"]: Decimal(str(b["amount"])) for b in w["balances"]}[cur]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--api", required=True)
    p.add_argument("--client-id", required=True)
    p.add_argument("--region", default="us-east-1")
    args = p.parse_args()
    w = Wallet(args)
    score, results = 0, []

    def check(name, points, fn):
        nonlocal score
        try:
            ok, detail = fn()
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"{type(e).__name__}: {e}"
        score += points if ok else 0
        mark = f"{GREEN}✔{END}" if ok else f"{RED}✘{END}"
        print(f" {mark} {name:<58} {points if ok else 0:>3}/{points}  {DIM}{detail or ''}{END}")
        results.append(ok)

    print(f"\n{BOLD}FINTECH BUILDERS · Desafio{END}  {DIM}{w.api}{END}\n")
    tokens = {}

    def t_signup():
        tokens["a"], tokens["b"] = w.new_user(), w.new_user()
        return True, "2 usuarios creados"
    check("1. Registro e inicio de sesion con Cognito", 5, t_signup)
    a, b = tokens.get("a"), tokens.get("b")

    def t_auth():
        s1, _ = w.call(None, "GET", "/wallet")
        s2, _ = w.call("Bearer token-falso", "GET", "/wallet")
        return s1 == 401 and s2 == 401, f"sin token={s1}, token falso={s2}"
    check("2. El API rechaza requests sin JWT valido (401)", 10, t_auth)

    def t_new_wallet():
        s, body = w.call(a, "GET", "/wallet")
        got = {x["currency"]: Decimal(str(x["amount"])) for x in body.get("balances", [])}
        return s == 200 and got == {"BOB": 0, "USD": 0, "USDT": 0}, str({k: str(v) for k, v in got.items()})
    check("3. Billetera nueva: BOB, USD y USDT en 0", 10, t_new_wallet)

    def t_income():
        s, _ = w.call(a, "POST", "/transactions", {"type": "income", "currency": "BOB", "amount": "1000"})
        bal = w.balance(a, "BOB")
        return s in (200, 201) and bal == 1000, f"status={s}, BOB={bal}"
    check("4. Un ingreso aumenta el saldo", 10, t_income)

    def t_expense():
        s, _ = w.call(a, "POST", "/transactions", {"type": "expense", "currency": "BOB", "amount": "250.75"})
        bal = w.balance(a, "BOB")
        return s in (200, 201) and bal == Decimal("749.25"), f"status={s}, BOB={bal}"
    check("5. Un gasto disminuye el saldo", 10, t_expense)

    def t_overdraft():
        s, _ = w.call(a, "POST", "/transactions", {"type": "expense", "currency": "BOB", "amount": "100000"})
        s2, _ = w.call(a, "POST", "/transactions", {"type": "expense", "currency": "BOB", "amount": "-5"})
        bal = w.balance(a, "BOB")
        return 400 <= s < 500 and 400 <= s2 < 500 and bal == Decimal("749.25"), f"sobregiro={s}, negativo={s2}, BOB={bal}"
    check("6. Sin sobregiros ni montos negativos (y el saldo no cambia)", 15, t_overdraft)

    def t_precision():
        w.call(a, "POST", "/transactions", {"type": "income", "currency": "USD", "amount": 0.1})
        w.call(a, "POST", "/transactions", {"type": "income", "currency": "USD", "amount": 0.2})
        bal = w.balance(a, "USD")
        return bal == Decimal("0.3"), f"0.1 + 0.2 = {bal}"
    check("7. Precision: 0.1 + 0.2 = 0.30 exacto (nada de float)", 10, t_precision)

    def t_conversion():
        _, cfg = w.call(a, "GET", "/rates")
        rates, spread = cfg["rates"], int(cfg.get("spreadBps", 0))
        expected = (Decimal("100") / Decimal(str(rates["BOB"])) * Decimal(str(rates["USDT"]))
                    * (Decimal(10000 - spread) / 10000))
        before = w.balance(a, "USDT")
        s, _ = w.call(a, "POST", "/conversions", {"from": "BOB", "to": "USDT", "amount": "100"})
        got = w.balance(a, "USDT") - before
        bob = w.balance(a, "BOB")
        ok = s in (200, 201) and abs(got - expected) <= Decimal("0.01") and bob == Decimal("649.25")
        return ok, f"recibido={got}, esperado≈{expected:.2f}, BOB={bob}"
    check("8. Conversion BOB→USDT coherente con GET /rates", 10, t_conversion)

    def t_idempotency():
        key = {"Idempotency-Key": secrets.token_hex(8)}
        before = w.balance(a, "USDT")
        for _ in range(3):
            w.call(a, "POST", "/transactions", {"type": "income", "currency": "USDT", "amount": "5"}, key)
        got = w.balance(a, "USDT") - before
        return got == 5, f"3 reintentos con la misma llave sumaron {got}"
    check("9. Idempotencia: reintentos con la misma llave no duplican", 10, t_idempotency)

    def t_history():
        s, h = w.call(a, "GET", "/transactions")
        items = h.get("items", [])
        dates = [i.get("createdAt", "") for i in items]
        s2, hb = w.call(b, "GET", "/transactions")
        isolated = s2 == 200 and len(hb.get("items", [])) == 0 and w.balance(b, "BOB") == 0
        ok = s == 200 and len(items) >= 5 and dates == sorted(dates, reverse=True) and isolated
        return ok, f"{len(items)} movimientos, orden desc={dates == sorted(dates, reverse=True)}, aislado={isolated}"
    check("10. Historial (reciente primero) y datos aislados por usuario", 10, t_history)

    color = GREEN if score >= 80 else (RED if score < 50 else "")
    print(f"\n {BOLD}Puntaje: {color}{score}/100{END}\n")
    sys.exit(0 if score == 100 else 1)


if __name__ == "__main__":
    main()
