"""Small conversion helpers for structured JSON attributes."""

from pydantic import JsonValue


def number(value: JsonValue | None, default: float = 0.0) -> float:
    """Return a float for JSON numbers and numeric strings, otherwise the default."""
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return default
    return default


def integer(value: JsonValue | None, default: int = 0) -> int:
    """Return an integer derived from a structured JSON value."""
    return int(number(value, float(default)))


def text(value: JsonValue | None, default: str = "") -> str:
    """Return a string only when the structured value is actually a string."""
    return value if isinstance(value, str) else default
