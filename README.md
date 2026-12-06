# Indian Stock Market Analysis Tool

## Options Signal Engine (new)

Suggests option-buying trades on NIFTY, BANKNIFTY, FINNIFTY, SENSEX and liquid F&O stocks, for **intraday** (5-min) and **positional** (2–10 day) styles. Each suggestion gives:

- the contract (CE/PE, strike, expiry), with entry, stop loss, T1 and T2 on both the **underlying** and the **premium**
- **confidence = backtested win probability** for that setup on that symbol in the current regime (trend × India VIX band). Small samples are shrunk toward the strategy-wide rate, and the sample size is always shown
- expectancy in R, delta, theta and IV, plus position size in lots from your capital and risk %

> **Read-only by design: the app never places, modifies, cancels or exits a real order.** You review the
> suggestions and place any trade yourself in your broker's app. "Virtual buy" / paper trades are local
> records only. This is enforced in code (`src/safety.py`), not by a setting:
> - `ORDERS_ENABLED = False` is a code constant, deliberately not read from `.env`, settings or the UI
> - every broker's `place_order` / `modify_order` / `cancel_order` / `exit_position` raises `TradingDisabled`
> - every mStock HTTP request must match an allowlist of read-only endpoints (login, scrip master, quotes,
>   history, option chain), checked both in the request helper and as a transport adapter on the session
> - the web API has no order route; order-like paths get 403, and the server refuses to start if one appears
> - tests cover all of the above and scan the source for order endpoints
>
> Order placement, if ever added, is a deliberate future version: a code change in `src/safety.py`, new tests
> and an explicit per-order confirmation in the UI.

**Setup on any PC (Windows, macOS, Linux), one command:** `python install.py`
It creates `.venv`, installs `requirements.txt`, creates `.env` from `.env.example` and builds the UI.
Needs Python 3.11+ and Node.js 18+. Options: `--offline` (uv cache only), `--skip-web`, `--skip-tests`.

**Run:** `run_app.bat` (Windows) or `./run_app.sh` (macOS/Linux), then open http://localhost:8000. For UI hot reload use `run_app.bat dev` (http://localhost:5173).

**mStock setup:** fill the `MSTOCK_*` keys in `.env` (see `.env.example`), then run `.venv\Scripts\python scripts\mstock_probe.py --type A` (or `--type B`) once to check the connection.

**Tests:** `.venv\Scripts\python -m pytest tests`

### How it works
| Layer | Path | Notes |
|---|---|---|
| Data sources | `src/brokers/` | `BrokerClient` protocol: Yahoo (no login), mStock Type A and Type B (`src/brokers/mstock/`, TOTP login, token cached for the day). Switch in Settings. Each source has its own candle cache and backtests. Order placement is deliberately not implemented. |
| Watchlist categories | `src/marketdata/categories.py` | Index membership, sectors (Nifty 500 industry) and the F&O list with lot sizes, from NSE's official CSVs, cached weekly. Pick several categories and combine them with "match all" (F&O AND Banks) or "match any". |
| Candle cache | `src/marketdata/store.py` | Parquet per symbol/interval in `data/candles`, topped up incrementally. Intraday history accumulates over time, since Yahoo only serves about 60 days of 5-min bars. |
| Indicators | `src/indicators/` | Pure pandas and causal (tested: adding future bars never changes past values). |
| Strategies | `src/strategies/` | Intraday: ORB+VWAP, VWAP pullback, Supertrend+EMA, CPR breakout. Positional: EMA pullback, Bollinger squeeze, Donchian breakout, RSI(2) reversion. |
| Backtester | `src/backtest/` | Next-bar fills, stop assumed first if a bar hits both levels, half off at T1 then stop to breakeven, costs deducted, intraday flat by 15:15. |
| Confidence | `src/scoring/` | Hierarchical Beta shrinkage: strategy, then symbol, then regime. |
| Options | `src/options/` | Black-Scholes repricing of the levels (with time decay), expiry rules, strike choice (ATM intraday, 1 ITM positional), lot sizing. |
| API and UI | `src/api/app.py`, `web/` | FastAPI plus React/TypeScript/Tailwind/TradingView lightweight-charts. Scans every 5 minutes in market hours. |
| Journal | `data/journal.db` | Every suggestion is paper-tracked against later candles, so live accuracy can be compared with backtest confidence. |

### Known limitations
- Backtests run on the underlying. Option premium P&L (theta, IV changes) is modelled, not replayed.
- Without a live option chain (Yahoo mode), premiums and IV are estimates; check the real quote before entering.
- Stock lot sizes and exact expiry dates (holiday shifts) come from the broker instrument master once mStock is connected.
- Legacy `main.py` CLI: the F&O buildup scan uses simulated OI data and is deprecated.


A comprehensive, modular tool for Indian stock market analysis with predictions for intraday and swing trading strategies.

## Features

- **Multi-Strategy Analysis**: Supports both intraday and swing trading strategies
- **Modular Architecture**: Clean, extensible design using Strategy and Factory patterns
- **Indian Market Focus**: Optimized for NSE/BSE stocks with Indian market specifics
- **Technical Analysis**: Multiple technical indicators and chart patterns
- **Risk Management**: Built-in risk assessment and position sizing
- **Real-time Data**: Integration with market data providers
- **Backtesting**: Historical performance analysis


## Project Structure

```
src/
├── core/                   # Core business logic
│   ├── strategies/         # Trading strategies
│   ├── indicators/         # Technical indicators
│   ├── analyzers/          # Market analyzers
│   └── patterns/           # Chart patterns
├── data/                   # Data layer
│   ├── providers/          # Data source providers
│   ├── repositories/       # Data repositories
│   └── models/             # Data models
├── services/               # Business services
├── utils/                  # Utility functions
└── config/                 # Configuration
```

## Installation

Run `python install.py` once (see the top of this README); it sets up everything in `.venv`.
The original command-line tool still works from the same environment:

```bash
.venv/Scripts/python main.py      # Windows
.venv/bin/python main.py          # macOS / Linux
```

Old setup scripts are kept in `legacy/` for reference only.


## Configuration

Edit `config/settings.py` to configure:
- Data providers (Yahoo Finance, NSE API, etc.)
- Trading parameters
- Risk management settings
- Strategy parameters

## Usage Examples

### Intraday Analysis
```python
from src.core.strategies import IntradayStrategy
from src.services.market_service import MarketService

strategy = IntradayStrategy()
service = MarketService()
recommendations = service.analyze_stocks(['RELIANCE', 'TCS', 'INFY'], strategy)
```

### Swing Trading Analysis
```python
from src.core.strategies import SwingTradingStrategy
from src.services.market_service import MarketService

strategy = SwingTradingStrategy()
service = MarketService()
recommendations = service.analyze_stocks(['HDFC', 'ICICIBANK'], strategy)
```

## Supported Indicators

- Moving Averages (SMA, EMA, WMA)
- RSI (Relative Strength Index)
- MACD (Moving Average Convergence Divergence)
- Bollinger Bands
- Stochastic Oscillator
- Volume indicators
- Support/Resistance levels

## Risk Management

- Position sizing based on portfolio percentage
- Stop-loss recommendations
- Risk-reward ratio calculations
- Maximum drawdown limits

## Data Sources

- Yahoo Finance (Free)
- NSE Official API
- BSE API
- Alpha Vantage
- Custom data providers

## Contributing

1. Fork the repository
2. Create a feature branch
3. Make your changes
4. Add tests
5. Submit a pull request

## Disclaimer

This tool is for educational and research purposes only. Past performance does not guarantee future results. Always consult with a financial advisor before making investment decisions.

## License

MIT License
