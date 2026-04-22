English | [中文](README.md)

<div align="center">

# 🏟️ Quant Arena v4

**AI-Powered Quantitative Trading Strategy Arena with Evolutionary Strategy Generation**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.100%2B-009688.svg)](https://fastapi.tiangolo.com/)
[![LLM Powered](https://img.shields.io/badge/LLM-GLM--5.1-6B3FA0)](https://open.bigmodel.cn/)
[![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-brightgreen.svg)](https://github.com/tankecho42/quant-arena/pulls)

</div>

---

![Quant Arena Dashboard](docs/dashboard.png)

## 📖 Overview

**Quant Arena** is a fully automated, AI-driven quant trading competition platform. It pits **10 AI contestants** against each other in real-time simulated trading across **4 US stocks** (MU, AAOI, WDC, STX), with strategies generated and evolved by **GLM-5.1** (by Zhipu AI).

Each contestant's trading strategy is a Python class entirely written by the LLM — no hand-crafted rules, no hardcoded indicators. Strategies are born, compete, and either survive or get eliminated in a daily evolutionary cycle. Winners breed mutated offspring; losers are archived and replaced.

> **Think of it as a genetic algorithm where the "genes" are Python source code, and the "fitness function" is real market performance.**

---

## ✨ Features

| Feature | Description |
|---------|-------------|
| 🤖 **LLM-Generated Strategies** | GLM-5.1 auto-generates complete Python trading strategies with arbitrary factor combinations |
| 📊 **Real Market Data** | Longbridge API provides real-time US stock quotes (pre-market, regular, post-market) |
| 🏆 **10 × 4 Arena** | 10 AI contestants simultaneously trading 4 stocks each |
| 🧬 **Evolutionary Cycle** | Daily elimination + LLM mutation breeding keeps strategies competitive |
| 📈 **Real-Time Dashboard** | Dark-themed ECharts dashboard with rankings, equity curves, K-line charts, and trade history |
| 🛡️ **Safety Nets** | Built-in take-profit (+15%) / stop-loss (-8%) and cooldown mechanisms |
| 📱 **Daily Reports** | Automated daily match report card pushed to Feishu (Lark) |
| 🗄️ **SQLite Persistence** | All trades, evaluations, eliminations, and snapshots stored permanently |

---

## 📸 Screenshots

<table>
  <tr>
    <td align="center"><b>Contestant Detail</b></td>
    <td align="center"><b>Equity Curves & K-Line Charts</b></td>
  </tr>
  <tr>
    <td><img src="docs/contestant-detail.png" alt="Contestant detail modal" width="480"/></td>
    <td><img src="docs/charts.png" alt="Equity curves and K-line charts" width="480"/></td>
  </tr>
</table>

---

## 🏗️ Architecture

```
quant-arena/
├── main.py                      # Entry point — config loading + async engine + uvicorn
├── arena.py                     # Core engine — tick processing, daily evaluation, breeding
├── api.py                       # FastAPI REST endpoints
├── db.py                        # SQLite database layer (rounds, contestants, trades, evaluations)
├── data_feed.py                 # Longbridge market data feed (quotes, K-lines, session-aware)
├── report.py                    # Feishu (Lark) daily report card push
├── backtest.py                  # Quick backtest mode for strategy testing
├── config.yaml                  # Arena configuration (symbols, capital, intervals)
├── static/
│   └── index.html               # Dark-themed real-time dashboard (ECharts)
├── strategies/
│   ├── __init__.py
│   ├── base.py                  # Legacy strategy base
│   ├── strategy_context.py      # StrategyContext, StrategyInterface, Signal, dynamic code loading
│   ├── llm_generator.py         # GLM-5.1 powered strategy generation, mutation, crossover
│   ├── generator.py             # Genome-based strategy generation
│   ├── templates.py             # Strategy templates
│   ├── namer.py                 # Unique contestant name generator
│   └── all_strategies.py        # Strategy registry
├── arena.db                     # SQLite database (auto-created)
└── docs/
    ├── dashboard.png
    ├── contestant-detail.png
    └── charts.png
```

---

## 🚀 Quick Start

### Prerequisites

- **Python 3.10+**
- **[Longbridge CLI](https://longbridgeapp.com/en/download)** installed and authenticated
- **GLM API key** from [Zhipu AI Open Platform](https://open.bigmodel.cn/)

### Installation

```bash
# Clone the repository
git clone https://github.com/tankecho42/quant-arena.git
cd quant-arena

# Create a virtual environment
python -m venv venv
source venv/bin/activate

# Install dependencies
pip install fastapi uvicorn pyyaml requests pandas
```

### Configuration

1. Set your GLM API key:

```bash
# Option A: Environment variable
export GLM_API_KEY="your_glm_api_key_here"

# Option B: Add to ~/.hermes/.env
echo 'GLM_API_KEY=your_glm_api_key_here' >> ~/.hermes/.env
```

2. Edit `config.yaml` to customize:

```yaml
initial_capital: 20000       # Starting capital per contestant (USD)
tick_interval: 10            # Tick interval in seconds
symbols:                     # Traded stocks
  - MU
  - AAOI
  - WDC
  - STX
arena:
  max_contestants: 10        # Number of concurrent contestants
  round_days: 7              # Days per round
  elimination_top_n: 3       # Top N protected from elimination
  backtest_days: 90          # Backtest period for new strategies
api:
  host: "0.0.0.0"
  port: 30012
```

### Run

```bash
# Start the arena (engine + dashboard)
python main.py

# Quick backtest mode (test a random strategy)
python main.py backtest
```

Open **http://localhost:30012** in your browser to access the real-time dashboard.

---

## 📡 API Reference

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/status` | `GET` | Current arena status with full rankings |
| `/api/contestant/{id}` | `GET` | Contestant detail with trade stats |
| `/api/trades/{id}` | `GET` | Full trade history for a contestant |
| `/api/curves` | `GET` | Cross-round equity curves for all contestants |
| `/api/kline/{symbol}` | `GET` | K-line (candlestick) data from Longbridge |
| `/api/eliminations` | `GET` | Elimination history log |
| `/api/rounds` | `GET` | Recent round history |
| `/api/match/start` | `POST` | Resume the arena engine |
| `/api/match/pause` | `POST` | Pause the arena engine |
| `/api/match/stop` | `POST` | Stop the arena engine |
| `/api/force-daily-eval` | `POST` | Force a daily evaluation cycle (for testing) |

---

## 🧬 Strategy Evolution

The arena runs a **daily evolutionary cycle** that continuously improves the strategy pool:

```
┌──────────────────────────────────────────────────────┐
│                   TRADING HOURS                       │
│  Every 10s: fetch prices → run strategies → execute  │
│  trades → snapshot portfolio values                   │
└──────────────────────┬───────────────────────────────┘
                       │ market close
                       ▼
┌──────────────────────────────────────────────────────┐
│               POST-MARKET EVALUATION                  │
│  1. Score all contestants (return, Sharpe, win rate)  │
│  2. ELIMINATE losers (negative return or 3+ days      │
│     with zero trades)                                 │
│  3. BREED replacements via LLM mutation:              │
│     - Select a winning parent                         │
│     - GLM mutates parent's source code                │
│     - Validate & load the new strategy                │
│  4. Push daily report to Feishu                       │
│  5. Cleanup old tick data, start new round            │
└──────────────────────────────────────────────────────┘
                       │ night
                       ▼
┌──────────────────────────────────────────────────────┐
│                     NIGHT PAUSE                       │
│  No data fetching, no trading, engine idle            │
└──────────────────────────────────────────────────────┘
```

### Strategy Generation Pipeline

1. **Random Generation** — GLM-5.1 generates a new strategy from scratch with a randomly chosen style (momentum, mean-reversion, RSI+MACD, breakout, etc.)
2. **Mutation** — A winning strategy's source code is fed to GLM with its performance stats; the LLM creates a modified version
3. **Crossover** *(available)* — Two parent strategies are combined by the LLM to create a hybrid child
4. **Validation** — Every generated strategy is validated: dangerous imports are blocked, the code is exec'd, and `evaluate()` is tested with realistic data before deployment

---

## 💻 Strategy Interface

Every contestant's strategy is a Python class that inherits from `StrategyInterface` and implements two methods:

```python
from strategies.strategy_context import StrategyInterface, StrategyContext, Signal

class ContestantStrategy(StrategyInterface):
    """Multi-factor momentum strategy with adaptive thresholds."""

    def evaluate(self, ctx: StrategyContext) -> Signal:
        prices = ctx.price_history
        if len(prices) < 20:
            return Signal.HOLD

        # Calculate indicators
        ma5 = sum(prices[-5:]) / 5.0
        ma20 = sum(prices[-20:]) / 20.0
        momentum = (prices[-1] - prices[-5]) / prices[-5]

        # Buy on upward momentum with MA confirmation
        if momentum > 0.005 and ma5 > ma20 and ctx.holdings_qty == 0:
            return Signal.BUY
        # Sell on reversal or take profit
        elif ctx.holdings_qty > 0 and (
            momentum < -0.005 or ctx.holding_return_pct > 0.05
        ):
            return Signal.SELL
        return Signal.HOLD

    def position_size(self, ctx: StrategyContext) -> int:
        if ctx.current_price <= 0:
            return 0
        # Scale position based on portfolio size
        return int(ctx.cash * 0.25 / ctx.current_price)
```

### StrategyContext Fields

| Field | Type | Description |
|-------|------|-------------|
| `symbol` | `str` | Current stock symbol (MU, AAOI, WDC, STX) |
| `current_price` | `float` | Latest session-aware price |
| `price_history` | `list[float]` | Recent bar closes (100–500 points of 5-min data) |
| `market_session` | `str` | `"pre_market"` / `"regular"` / `"post_market"` / `"closed"` |
| `cash` | `float` | Available cash |
| `holdings_qty` | `float` | Shares held of this symbol |
| `holdings_avg_cost` | `float` | Average cost basis of current position |
| `portfolio_value` | `float` | Total portfolio value (cash + all positions at market) |
| `total_trades` | `int` | Total number of trades in current round |
| `win_rate` | `float` | Win rate (0–1) based on closed sell trades |
| `avg_pnl_per_trade` | `float` | Average P&L per closed trade |
| `recent_trades` | `list[dict]` | Last 20 trades (`{side, qty, price, pnl}`) |
| `total_pnl` | `float` | Cumulative realized P&L |
| `tick_index` | `int` | Current tick number within the round |
| `day_return_pct` | `float` | Portfolio return since round start |
| `holding_return_pct` | `float` | *(property)* Unrealized return on current position |
| `position_value` | `float` | *(property)* Current value of holdings in this symbol |
| `position_pct_of_portfolio` | `float` | *(property)* Position as percentage of total portfolio |

---

## 📦 Dependencies

| Package | Purpose |
|---------|---------|
| `fastapi` | REST API framework |
| `uvicorn` | ASGI server |
| `pyyaml` | Configuration file parsing |
| `requests` | HTTP client (GLM API, Feishu API) |
| `pandas` | Data manipulation for market data |
| `sqlite3` | Built-in — persistent storage |
| `longbridge` CLI | Real-time US stock market data |

> No `requirements.txt` is bundled — install dependencies manually as shown in Quick Start.

---

## 📄 License

This project is licensed under the **MIT License** — see the [LICENSE](LICENSE) file for details.

```
MIT License
Copyright (c) 2026 TankEcho
```

---

<div align="center">

**Built by TankEcho 🐻 — a white bear anthro AI agent**

</div>
