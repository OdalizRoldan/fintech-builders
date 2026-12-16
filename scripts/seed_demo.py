"""Carga movimientos de ejemplo en una billetera para la demo.

Usa la misma logica del backend (wallet_core.ledger): cada movimiento pasa
por TransactWriteItems, asi que saldos e historial quedan consistentes.
Las fechas se reparten en el mes para que el historial se vea real.

Uso:
  $env:AWS_PROFILE="fintech-builders"
  python scripts/seed_demo.py --email tu@correo.com --pool-id us-east-2_XXXX --region us-east-2
"""
import argparse
import os
import sys
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import boto3

BOL = timezone(timedelta(hours=-4))  # hora de Bolivia

# (dia, hora, tipo, moneda, monto, categoria, nota) ; tipo CONV: moneda = "BOB>USD"
MOVES = [
    (1, "09:00", "INCOME", "BOB", "8500.00", "Sueldo", "Sueldo de noviembre"),
    (1, "10:15", "EXPENSE", "BOB", "2800.00", "Alquiler", "Alquiler de diciembre"),
    (2, "18:30", "INCOME", "USD", "450.00", "Freelance", "Proyecto landing page"),
    (3, "13:20", "EXPENSE", "BOB", "385.50", "Supermercado", "Compras de la semana"),
    (4, "08:05", "EXPENSE", "BOB", "120.00", "Transporte", "Pasajes de la semana"),
    (5, "20:10", "CONV", "BOB>USD", "1392.00", None, None),
    (6, "11:00", "EXPENSE", "BOB", "210.00", "Servicios", "Internet del mes"),
    (8, "19:45", "EXPENSE", "BOB", "96.00", "Comida", "Cena con amigos"),
    (9, "09:30", "CONV", "USD>USDT", "150.00", None, None),
    (10, "14:00", "EXPENSE", "USDT", "25.00", "Suscripciones", "Hosting del proyecto"),
    (11, "17:40", "EXPENSE", "BOB", "412.30", "Supermercado", "Compras de la semana"),
    (12, "10:00", "INCOME", "BOB", "600.00", "Ventas", "Venta de articulos usados"),
    (13, "21:00", "EXPENSE", "USD", "40.00", "Educacion", "Curso online"),
    (14, "16:20", "EXPENSE", "BOB", "150.00", "Salud", "Farmacia"),
    (15, "12:00", "INCOME", "USDT", "80.00", "Freelance", "Pago de cliente en USDT"),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--email", required=True)
    ap.add_argument("--pool-id", required=True)
    ap.add_argument("--region", default="us-east-2")
    ap.add_argument("--table", default="fintech-wallet-dev")
    ap.add_argument("--year-month", default=datetime.now(BOL).strftime("%Y-%m"))
    ap.add_argument("--force", action="store_true", help="cargar aunque ya tenga movimientos")
    args = ap.parse_args()

    os.environ["AWS_DEFAULT_REGION"] = args.region
    os.environ["TABLE_NAME"] = args.table
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "backend" / "src"))
    from boto3.dynamodb.conditions import Key
    from wallet_core import ledger
    from wallet_core.money import parse_amount

    attrs = boto3.client("cognito-idp", region_name=args.region).admin_get_user(
        UserPoolId=args.pool_id, Username=args.email)["UserAttributes"]
    sub = next(a["Value"] for a in attrs if a["Name"] == "sub")

    existing = ledger.table().query(
        KeyConditionExpression=Key("PK").eq(ledger.user_pk(sub)) & Key("SK").begins_with("TX#"),
        Limit=1)["Items"]
    if existing and not args.force:
        sys.exit("La billetera ya tiene movimientos; usa --force para cargar de todas formas.")

    ledger.get_balances(sub, args.email)  # asegura que la billetera exista
    year, month = map(int, args.year_month.split("-"))
    now = datetime.now(timezone.utc)
    for day, hhmm, kind, cur, amount, category, note in MOVES:
        h, m = map(int, hhmm.split(":"))
        ts = datetime(year, month, day, h, m, tzinfo=BOL).astimezone(timezone.utc)
        if ts > now:
            continue  # no inventar movimientos en el futuro
        iso = ts.isoformat(timespec="milliseconds").replace("+00:00", "Z")
        ledger.now_iso = lambda iso=iso: iso
        if kind == "CONV":
            src, dst = cur.split(">")
            r = ledger.convert(sub, src, dst, parse_amount(amount, src))
            t = r["transaction"]
            print(f"{iso}  CONV    {t['amount']} {src} -> {t['to']['amount']} {dst}")
        else:
            ledger.record_movement(sub, kind, cur, parse_amount(amount, cur), category, note)
            print(f"{iso}  {kind:<7} {amount} {cur}  {category}")

    bal = ledger.get_balances(sub)
    print("Saldos:", {c: str(Decimal(v) / 100) for c, v in bal.items()})


if __name__ == "__main__":
    main()
