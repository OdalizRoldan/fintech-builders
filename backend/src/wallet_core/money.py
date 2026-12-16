"""Dinero sin sorpresas.

Regla de oro en fintech: NUNCA guardes dinero como float.
    0.1 + 0.2 == 0.30000000000000004
Guardamos enteros en la unidad minima (centavos) y calculamos con Decimal.
"""
from decimal import Decimal, InvalidOperation, ROUND_DOWN, ROUND_HALF_EVEN

CURRENCIES = {
    "BOB": {"symbol": "Bs", "name": "Boliviano", "decimals": 2},
    "USD": {"symbol": "$", "name": "Dolar estadounidense", "decimals": 2},
    # USDT on-chain usa 6 decimales; para la billetera mostramos 2.
    "USDT": {"symbol": "₮", "name": "Tether (USDT)", "decimals": 2},
}

MAX_AMOUNT = Decimal("1000000000")  # tope de cordura por operacion


class MoneyError(ValueError):
    pass


def _scale(currency: str) -> int:
    return 10 ** CURRENCIES[currency]["decimals"]


def check_currency(currency) -> str:
    cur = str(currency or "").upper().strip()
    if cur not in CURRENCIES:
        raise MoneyError(f"Moneda no soportada: {currency!r}. Usa una de {', '.join(CURRENCIES)}")
    return cur


def parse_amount(value, currency: str) -> int:
    """'12.50' (o 12.5) -> 1250 centavos. Rechaza negativos, cero y decimales de mas."""
    if isinstance(value, bool) or value is None:
        raise MoneyError("El monto es obligatorio")
    try:
        # str() primero: Decimal(0.1) arrastraria el error binario del float
        amount = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        raise MoneyError(f"Monto invalido: {value!r}")
    if not amount.is_finite() or amount <= 0:
        raise MoneyError("El monto debe ser mayor a cero")
    if amount > MAX_AMOUNT:
        raise MoneyError("El monto excede el maximo permitido")
    decimals = CURRENCIES[currency]["decimals"]
    if -amount.as_tuple().exponent > decimals:
        raise MoneyError(f"{currency} admite como maximo {decimals} decimales")
    return int(amount * _scale(currency))


def format_amount(minor: int, currency: str) -> str:
    """1250 -> '12.50'"""
    decimals = CURRENCIES[currency]["decimals"]
    value = Decimal(int(minor)) / _scale(currency)
    return str(value.quantize(Decimal(1).scaleb(-decimals)))


def money(minor: int, currency: str) -> dict:
    return {
        "currency": currency,
        "symbol": CURRENCIES[currency]["symbol"],
        "amount": format_amount(minor, currency),
        "amountMinor": int(minor),
    }


# --- Tasas de cambio -------------------------------------------------------
# Expresamos cada moneda como "unidades por 1 USD". Asi cualquier par sale de
# dos numeros:  BOB->USDT = rates[USDT] / rates[BOB]
# Los valores por defecto son de EJEMPLO; se configuran via PUT /rates.
DEFAULT_RATES = {
    "rates": {"USD": "1", "BOB": "6.96", "USDT": "1.00"},
    "spreadBps": 50,  # 50 puntos basicos = 0.50% de comision por conversion
}


def validate_rates(rates: dict, spread_bps) -> tuple[dict, int]:
    if not isinstance(rates, dict):
        raise MoneyError("'rates' debe ser un objeto {MONEDA: unidades por 1 USD}")
    clean = {}
    for cur in CURRENCIES:
        raw = rates.get(cur, "1" if cur == "USD" else None)
        if raw is None:
            raise MoneyError(f"Falta la tasa de {cur}")
        try:
            value = Decimal(str(raw))
        except (InvalidOperation, ValueError):
            raise MoneyError(f"Tasa invalida para {cur}: {raw!r}")
        if not value.is_finite() or value <= 0:
            raise MoneyError(f"La tasa de {cur} debe ser mayor a cero")
        clean[cur] = str(value)
    if Decimal(clean["USD"]) != 1:
        raise MoneyError("USD es la moneda base: su tasa debe ser 1")
    clean["USD"] = "1"
    try:
        spread = int(spread_bps)
    except (TypeError, ValueError):
        raise MoneyError("spreadBps debe ser un entero")
    if not 0 <= spread <= 1000:
        raise MoneyError("spreadBps debe estar entre 0 y 1000 (0% a 10%)")
    return clean, spread


def pair_rate(from_cur: str, to_cur: str, rates: dict) -> Decimal:
    """Cuantas unidades de `to_cur` da 1 unidad de `from_cur` (sin comision)."""
    return Decimal(rates[to_cur]) / Decimal(rates[from_cur])


def quote(amount_minor: int, from_cur: str, to_cur: str, rates: dict, spread_bps: int) -> dict:
    """Cotiza una conversion. La comision se cobra en la moneda destino y
    redondeamos hacia abajo lo que recibe el usuario (nunca regalamos centavos)."""
    if from_cur == to_cur:
        raise MoneyError("Las monedas de origen y destino deben ser distintas")
    rate = pair_rate(from_cur, to_cur, rates)
    amount = Decimal(amount_minor) / _scale(from_cur)
    gross = amount * rate
    net = gross * (Decimal(10000 - spread_bps) / 10000)
    gross_minor = int((gross * _scale(to_cur)).quantize(Decimal(1), rounding=ROUND_HALF_EVEN))
    receive_minor = int((net * _scale(to_cur)).quantize(Decimal(1), rounding=ROUND_DOWN))
    if receive_minor <= 0:
        raise MoneyError("El monto es demasiado pequeno para convertir")
    fee_minor = max(gross_minor - receive_minor, 0)
    return {
        "from": money(amount_minor, from_cur),
        "to": money(receive_minor, to_cur),
        "fee": money(fee_minor, to_cur),
        "rate": str(rate.quantize(Decimal("0.000001"))),
        "spreadBps": spread_bps,
    }


def value_in(balances_minor: dict, target: str, rates: dict) -> str:
    """Valoriza todos los saldos en una moneda (tasa media, sin comision)."""
    total = Decimal(0)
    for cur, minor in balances_minor.items():
        total += (Decimal(minor) / _scale(cur)) * pair_rate(cur, target, rates)
    return str(total.quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN))
