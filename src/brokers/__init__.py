"""Broker / data-source selection: "yahoo", "mstock_a" or "mstock_b"."""
import os

from .base import BrokerClient

SOURCES = {
    "yahoo": "Yahoo Finance (free, unofficial, no option chain)",
    "mstock_a": "mStock Type A",
    "mstock_b": "mStock Type B",
}


def load_env() -> None:
    """Re-read .env, letting edited values replace ones loaded earlier (so no restart is needed)."""
    try:
        from dotenv import load_dotenv
        load_dotenv(override=True)
    except ImportError:
        pass


def get_broker(source: str | None = None) -> BrokerClient:
    load_env()
    source = (source or os.getenv("BROKER", "yahoo")).lower()
    if source in ("mstock", "mstock_a", "mstock_b"):
        from .mstock import make_client
        return make_client("B" if source == "mstock_b" else "A")
    from .yahoo import YahooClient
    return YahooClient()
