"""Exact cent-valued market inputs; internal fee arithmetic remains unchanged."""
from decimal import Decimal, InvalidOperation
import json
import math

from fastapi import HTTPException, Request

CENT = Decimal("0.01")
MAX_MONEY = Decimal("9999999999.99")  # Existing PostgreSQL Numeric(12, 2).


def strict_money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or not 0 < amount <= MAX_MONEY:
            raise ValueError()
        cents = amount.quantize(CENT)
        if cents != amount:
            raise ValueError()
        return cents
    except (InvalidOperation, ValueError, TypeError):
        raise HTTPException(422, detail={"code": "INVALID_MARKET_MONEY",
            "message": "Price must be positive, finite, within storage limits and exact to cents."}) from None


async def finite_market_json(request: Request):
    """Reject raw NaN/Infinity/overflow before validation response serialization."""
    def invalid(_value):
        raise HTTPException(422, "Invalid market JSON number")
    def finite(value):
        number = float(value)
        if not math.isfinite(number):
            invalid(value)
        # Inspect the source token, not the float already parsed by Starlette.
        return Decimal(value)
    try:
        obj = json.loads(await request.body(), parse_constant=invalid, parse_float=finite)
        if isinstance(obj, dict):
            for name in ("amount", "start_price", "starting_price", "buyout_price", "max_amount"):
                if obj.get(name) is not None:
                    strict_money(obj[name])
    except (json.JSONDecodeError, UnicodeError):
        pass
