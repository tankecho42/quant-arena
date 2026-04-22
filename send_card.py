"""Send Feishu interactive card messages with tables for quant reports."""

import json
import sys
import requests

APP_ID = os.environ.get("FEISHU_APP_ID", "")


def get_app_secret() -> str:
    """Read app secret from .env file."""
    import os
    env_path = os.path.expanduser("~/.hermes/.env")
    with open(env_path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("FEISHU_APP_SECRET="):
                return line.split("=", 1)[1].strip()
    raise RuntimeError("FEISHU_APP_SECRET not found")


def get_token() -> str:
    """Get tenant access token."""
    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": APP_ID, "app_secret": get_app_secret()},
    )
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"Token error: {data}")
    return data["tenant_access_token"]


def send_card(chat_id: str, title: str, markdown_content: str, color: str = "blue"):
    """Send an interactive card with markdown content (supports tables)."""
    token = get_token()
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": title},
            "template": color,
        },
        "elements": [
            {"tag": "markdown", "content": markdown_content}
        ],
    }
    payload = {
        "receive_id": chat_id,
        "msg_type": "interactive",
        "content": json.dumps(card, ensure_ascii=False),
    }
    resp = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json=payload,
    )
    data = resp.json()
    if data.get("code") != 0:
        print(f"Error: {data}", file=sys.stderr)
        return False
    return True


def build_stock_card(symbol: str, trades: list, holdings: dict, perf: dict,
                     current_price: float = None) -> tuple[str, str]:
    """Build a card for a single stock. Returns (title, markdown)."""
    # Filter trades for this symbol
    sym_trades = [t for t in trades if t["symbol"] == symbol]
    buys = [t for t in sym_trades if t["side"] == "buy"]
    sells = [t for t in sym_trades if t["side"] == "sell"]
    total_pnl = sum(t["pnl"] for t in sells)

    # Holdings
    sym_holdings = {k: v for k, v in holdings.items() if k.startswith(f"{symbol}:")}

    lines = []
    # Holdings table
    if sym_holdings:
        lines.append("| 策略 | 持仓 | 成本 | 市值 |")
        lines.append("|:-----|-----:|-----:|-----:|")
        for key, h in sym_holdings.items():
            strategy = key.split(":")[1]
            price = current_price or h["avg_cost"]
            mkt_val = h["qty"] * price
            lines.append(f"| {strategy} | {h['qty']:.0f}股 | ${h['avg_cost']:.2f} | ${mkt_val:,.0f} |")

    # Trade summary
    lines.append(f"\n**交易**: 买入 {len(buys)} 笔 | 卖出 {len(sells)} 笔 | PnL: **${total_pnl:+,.2f}**")

    # Recent trades
    recent = sym_trades[:5]
    if recent:
        lines.append("\n| 时间 | 方向 | 数量 | 价格 | 策略 |")
        lines.append("|:-----|:----:|-----:|-----:|:-----|")
        for t in recent:
            ts = t["timestamp"][11:16] if len(t["timestamp"]) > 16 else t["timestamp"][:5]
            side = "🟢买" if t["side"] == "buy" else "🔴卖"
            lines.append(f"| {ts} | {side} | {t['qty']:.0f} | ${t['price']:.2f} | {t['strategy']} |")

    title = f"📊 {symbol}"
    color = "green" if total_pnl >= 0 else "red"
    return title, "\n".join(lines), color


def build_overview_card(status: dict, perf: dict) -> tuple[str, str]:
    """Build portfolio overview card."""
    total = status.get("portfolio") or {}
    total_value = total.get("total_value", status["cash"])
    cash = status["cash"]
    initial = 20000
    pnl = total_value - initial if total_value else cash - initial
    pct = pnl / initial * 100 if initial else 0

    lines = [
        f"**初始资金**: ${initial:,} | **现金**: ${cash:,.0f} | **总资产**: ${total_value:,.0f} | **PnL**: **${pnl:+,.0f} ({pct:+.1f}%)**",
        f"**Tick**: {status['tick_count']} | **市场**: {'🟢交易中' if status['market_open'] else '⏸休市'}",
        "",
    ]

    # Strategy performance
    lines.append("| 策略 | 交易 | 卖出 | 胜率 | PnL | Sharpe |")
    lines.append("|:-----|-----:|-----:|-----:|----:|-------:|")
    for name, p in perf.items():
        wr = f"{p['win_rate']:.0%}" if p['sells'] > 0 else "-"
        sharpe = f"{p['sharpe']:.2f}" if p['sells'] > 0 else "-"
        lines.append(f"| {name} | {p['trades']} | {p['sells']} | {wr} | ${p['pnl']:+,.0f} | {sharpe} |")

    color = "green" if pnl >= 0 else "red"
    return "💰 量化模拟 — 组合总览", "\n".join(lines), color


if __name__ == "__main__":
    # Usage: python send_card.py <chat_id> [full|quick]
    # full = overview + per-stock cards, quick = overview only
    chat_id = sys.argv[1] if len(sys.argv) > 1 else "oc_4ab466ca44e6cee354d643b377fb86fe"
    mode = sys.argv[2] if len(sys.argv) > 2 else "full"

    # Fetch data from engine API
    import urllib.request

    def api(path):
        return json.loads(urllib.request.urlopen(f"http://localhost:30011{path}").read())

    status = api("/api/status")
    perf = api("/api/performance")
    trades = api("/api/trades?limit=200")
    positions = api("/api/positions")
    holdings = status.get("holdings", {})

    # Overview card
    title, md, color = build_overview_card(status, perf)
    send_card(chat_id, title, md, color)

    if mode == "full":
        # Get current prices from latest trades
        prices = {}
        for t in trades:
            prices[t["symbol"]] = t["price"]

        symbols_with_data = set()
        for t in trades:
            symbols_with_data.add(t["symbol"])
        for k in holdings:
            symbols_with_data.add(k.split(":")[0])

        for symbol in sorted(symbols_with_data):
            title, md, color = build_stock_card(
                symbol, trades, holdings, perf,
                current_price=prices.get(symbol),
            )
            send_card(chat_id, title, md, color)

    print(f"Sent {len(symbols_with_data) + 1 if mode == 'full' else 1} cards")
