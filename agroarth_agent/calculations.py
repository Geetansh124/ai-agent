import re
from decimal import Decimal, ROUND_HALF_UP, localcontext


_NUMBER = re.compile(r"\d{1,15}(?:\.\d{1,8})?", re.ASCII)
_KILOGRAMS = {"g": Decimal("0.001"), "kg": Decimal(1),
              "quintal": Decimal(100), "tonne": Decimal(1000)}


def _number(value: str) -> Decimal:
    if not _NUMBER.fullmatch(value.strip()):
        raise ValueError("Use a non-negative decimal written with digits and an optional decimal point.")
    return Decimal(value.strip())


def _format(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def calculate_farm_totals(
    quantity: str, weight_per_item: str, weight_unit: str, price_per_kg: str = ""
) -> dict:
    """Compute a shipment's weight in kg and optional gross revenue in INR.

    Args:
        quantity: Number of items as a decimal string.
        weight_per_item: Weight per item as a decimal string.
        weight_unit: One of g, kg, quintal, tonne.
        price_per_kg: Quoted INR per kg as a decimal string, or empty if no price was supplied.
    """
    try:
        count, unit_weight = _number(quantity), _number(weight_per_item)
        rate = _number(price_per_kg) if price_per_kg else None
        factor = _KILOGRAMS[weight_unit.strip().lower()]
    except (ValueError, KeyError):
        return {"error": "Provide non-negative decimal values and a weight unit of g, kg, quintal, or tonne."}

    with localcontext() as context:
        context.prec = 90
        total = count * unit_weight * factor
        result = {"weight_kg": _format(total),
                  "weight_formula": f"{_format(count)} × {_format(unit_weight)} × {_format(factor)} kg"}
        if rate is not None:
            revenue = (total * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            result.update(revenue_inr=format(revenue, "f"),
                          revenue_formula=f"{_format(total)} kg × {_format(rate)} INR/kg")
    return result


def convert_weight(amount: str, from_unit: str, to_unit: str) -> dict:
    """Convert a non-negative decimal weight between g, kg, quintal, and tonne."""
    try:
        value = _number(amount)
        unit_in, unit_out = from_unit.strip().lower(), to_unit.strip().lower()
        source, target = _KILOGRAMS[unit_in], _KILOGRAMS[unit_out]
    except (ValueError, KeyError):
        return {"error": "Provide a non-negative decimal and weight units of g, kg, quintal, or tonne."}

    with localcontext() as context:
        context.prec = 45
        converted = value * source / target
    return {"value": _format(converted), "unit": unit_out,
            "formula": f"{_format(value)} × {_format(source)} ÷ {_format(target)}"}
