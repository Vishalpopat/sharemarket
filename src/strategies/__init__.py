from .base import LONG, SHORT, Signal, Strategy, add_regime
from .intraday import INTRADAY
from .positional import POSITIONAL
from .proven import PROVEN

ALL = {s.name: s for s in INTRADAY + POSITIONAL + PROVEN}


def by_style(style: str) -> list[Strategy]:
    return [s for s in ALL.values() if s.style == style]
