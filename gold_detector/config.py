"""Non-secret configuration defaults (spec section 16)."""

from datetime import timedelta, timezone
from decimal import Decimal

APP_NAME = "Gold Detector"
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

DELTA_REST = "https://api.india.delta.exchange"
BYBIT_REST = "https://api.bybit.com"

# Only these hosts may ever be fetched (spec 15.1: allowlist official hosts).
ALLOWED_HOSTS = frozenset({"api.india.delta.exchange", "api.bybit.com"})

ASSETS = ("BTC", "ETH", "XAUT")
CALL, PUT = "CALL", "PUT"

DIR_DELTA_LONG = "DELTA_LONG_BYBIT_SHORT"
DIR_BYBIT_LONG = "BYBIT_LONG_DELTA_SHORT"

# Catalog (instrument metadata) is refreshed far less often than quotes.
CATALOG_TTL_S = 300
QUOTE_TTL_S = 4  # shared across browser sessions, so N viewers != N x requests

HTTP_TIMEOUT = (5, 15)  # connect, read seconds
MAX_RESPONSE_BYTES = 25 * 1024 * 1024

# FX (spec 7): Delta India uses a fixed INR/USD conversion; Bybit USDT/INR is a
# user-entered assumption (104 in the spec is an example, not a quote).
DELTA_INR_PER_USD = Decimal("85")
BYBIT_INR_PER_USDT_EXAMPLE = Decimal("104")

GST_RATE = Decimal("0.18")
