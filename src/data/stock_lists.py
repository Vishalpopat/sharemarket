"""Stock universes for the legacy CLI scanner (Yahoo '.NS' symbols).

These are static snapshots and drift as NSE rebalances indices; the new engine takes its F&O universe
from src/marketdata/universe.py (and from the broker instrument master once mStock is connected).
"""
from ..marketdata import universe

_NS = lambda names: [f"{n}.NS" for n in names]

NIFTY_50 = _NS([
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK", "BAJAJ-AUTO", "BAJFINANCE",
    "BAJAJFINSV", "BEL", "BHARTIARTL", "CIPLA", "COALINDIA", "DRREDDY", "EICHERMOT", "ETERNAL",
    "GRASIM", "HCLTECH", "HDFCBANK", "HDFCLIFE", "HINDALCO", "HINDUNILVR", "ICICIBANK", "INDIGO",
    "INFY", "ITC", "JIOFIN", "JSWSTEEL", "KOTAKBANK", "LT", "M&M", "MARUTI", "MAXHEALTH", "NESTLEIND",
    "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE", "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TCS",
    "TATACONSUM", "TMPV", "TATASTEEL", "TECHM", "TITAN", "TRENT", "ULTRACEMCO", "WIPRO",
])
BANKING = _NS(["HDFCBANK", "ICICIBANK", "SBIN", "KOTAKBANK", "AXISBANK", "INDUSINDBK", "BANKBARODA",
               "PNB", "FEDERALBNK", "IDFCFIRSTB", "AUBANK", "CANBK"])
IT = _NS(["TCS", "INFY", "HCLTECH", "WIPRO", "TECHM", "LTIM", "PERSISTENT", "COFORGE", "MPHASIS", "OFSS"])
PHARMA = _NS(["SUNPHARMA", "DRREDDY", "CIPLA", "DIVISLAB", "LUPIN", "AUROPHARMA", "ZYDUSLIFE",
              "TORNTPHARM", "ALKEM", "BIOCON"])
AUTO = _NS(["MARUTI", "M&M", "TMPV", "BAJAJ-AUTO", "EICHERMOT", "HEROMOTOCO", "TVSMOTOR", "ASHOKLEY",
            "BHARATFORG", "MOTHERSON"])
FMCG = _NS(["HINDUNILVR", "ITC", "NESTLEIND", "BRITANNIA", "TATACONSUM", "DABUR", "GODREJCP", "MARICO",
            "COLPAL", "VBL"])
METALS = _NS(["TATASTEEL", "JSWSTEEL", "HINDALCO", "VEDL", "SAIL", "NMDC", "JINDALSTEL", "NATIONALUM",
              "HINDZINC", "COALINDIA"])
OIL_GAS = _NS(["RELIANCE", "ONGC", "IOC", "BPCL", "HINDPETRO", "GAIL", "OIL", "PETRONET", "IGL", "GUJGASLTD"])
POWER = _NS(["NTPC", "POWERGRID", "TATAPOWER", "ADANIPOWER", "NHPC", "JSWENERGY", "TORNTPOWER",
             "ADANIGREEN", "CESC", "SJVN"])
# Partial lists (not the full 150-stock indices).
MIDCAP_150 = _NS(["PERSISTENT", "COFORGE", "MPHASIS", "AUBANK", "FEDERALBNK", "IDFCFIRSTB", "LUPIN",
                  "AUROPHARMA", "TVSMOTOR", "ASHOKLEY", "BHARATFORG", "VOLTAS", "POLYCAB", "CUMMINSIND",
                  "TATACOMM", "PIIND", "MUTHOOTFIN", "INDHOTEL", "DIXON", "SUPREMEIND"])
SMALLCAP_150 = _NS(["CESC", "SJVN", "IEX", "CDSL", "ANGELONE", "BSOFT", "KPITTECH", "RADICO", "CAMS",
                    "NATIONALUM", "HFCL", "RBLBANK", "IRCON", "NBCC", "SONACOMS"])
FNO_STOCKS = _NS(list(universe.STOCKS))

ALL_CATEGORIES = {
    "NIFTY_50": NIFTY_50, "BANKING": BANKING, "IT": IT, "PHARMA": PHARMA, "AUTO": AUTO, "FMCG": FMCG,
    "METALS": METALS, "OIL_GAS": OIL_GAS, "POWER": POWER, "MIDCAP_150": MIDCAP_150,
    "SMALLCAP_150": SMALLCAP_150, "FNO_STOCKS": FNO_STOCKS,
}

FNO_INDICES = {
    u.symbol: {"symbol": u.yahoo, "name": u.symbol, "lot_size": u.lot_size,
               "expiry": "Weekly" if u.weekly_expiry else "Monthly"}
    for u in universe.INDICES.values()
}


def get_stock_list(category: str) -> list[str]:
    return list(ALL_CATEGORIES.get(category.upper(), []))


def count_stocks_in_categories() -> dict[str, int]:
    return {k: len(v) for k, v in ALL_CATEGORIES.items()}
