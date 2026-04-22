"""Arena Feishu report — daily match results card.

v4: 10 contestants × 4 stocks, global ranking.
"""

import json
import os
import sys
import yaml
import requests
from pathlib import Path
from datetime import datetime, timezone, timedelta

CST = timezone(timedelta(hours=8))


def _get_token() -> tuple[str, str]:
    env_path = Path.home() / ".hermes" / ".env"
    app_id = app_secret = ""
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            if line.startswith("FEISHU_APP_ID="):
                app_id = line.split("=", 1)[1].strip()
            if line.startswith("FEISHU_APP_SECRET="):
                val = line.split("=", 1)[1].strip()
                if val and not val.startswith("#"):
                    app_secret = val
    return app_id, app_secret


def _get_access_token() -> str:
    app_id, app_secret = _get_token()
    resp = requests.post(
        "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": app_id, "app_secret": app_secret},
        timeout=10,
    )
    return resp.json().get("tenant_access_token", "")


def _send_card(chat_id: str, card: dict):
    token = _get_access_token()
    if not token:
        print("ERROR: no feishu token")
        return
    resp = requests.post(
        "https://open.feishu.cn/open-apis/im/v1/messages",
        params={"receive_id_type": "chat_id"},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        json={
            "receive_id": chat_id,
            "msg_type": "interactive",
            "content": json.dumps(card),
        },
        timeout=10,
    )
    return resp.json()


def send_arena_report(config_path: str = "config.yaml", chat_id: str = None):
    sys.path.insert(0, str(Path(__file__).parent))
    from db import ArenaDB

    config_path = Path(__file__).parent / config_path
    with open(config_path) as f:
        config = yaml.safe_load(f)

    db = ArenaDB(config.get("db_path", "arena.db"))
    chat_id = chat_id or os.environ.get(
        "FEISHU_CHAT_ID", "oc_4ab466ca44e6cee354d643b377fb86fe"
    )

    initial = config.get("initial_capital", 20000)
    symbols = config.get("symbols", [])

    latest_round = db.get_active_round()
    round_id = latest_round["round_id"] if latest_round else None

    # Build global rankings
    contestants = db.get_active_contestants()
    rankings = []
    for c in contestants:
        cash = c["cash"]
        holdings = json.loads(c["holdings"]) if isinstance(c["holdings"], str) else c["holdings"]
        desc = (c.get("description") or "unknown")[:50]
        hold_val = sum(h.get("qty", 0) * h.get("avg_cost", 0) for h in holdings.values())
        total = cash + hold_val
        ret_pct = (total - initial) / initial * 100

        trades = db.get_trades(c["contestant_id"], round_id) if round_id else []
        pnls = [t["pnl"] for t in trades if t["side"] == "sell" and t.get("pnl")]
        wr = sum(1 for p in pnls if p > 0) / len(pnls) * 100 if pnls else 0

        # Format holdings summary
        hold_parts = []
        for sym, h in holdings.items():
            hold_parts.append(f"{sym}:{h['qty']:.0f}")
        hold_str = " ".join(hold_parts) if hold_parts else "空仓"

        rankings.append({
            "name": c["name"],
            "desc": desc,
            "gen": c["generation"],
            "total": total,
            "ret_pct": ret_pct,
            "trades": len(trades),
            "wr": wr,
            "holdings": hold_str,
        })

    rankings.sort(key=lambda x: x["ret_pct"], reverse=True)

    # Eliminations
    elim_history = db.get_elimination_history(20)
    today_elims = [e for e in elim_history if e.get("round_id") == round_id] if round_id else []

    # Build card
    now = datetime.now(CST).strftime("%m-%d %H:%M")
    header = {
        "template": "blue",
        "title": {"tag": "plain_text", "content": f"🏟️ 策略竞技场日报 ({now})"},
    }

    elements = []

    # Global leaderboard
    elements.append({"tag": "markdown", "content": "**🏆 全局排名 (10选手 × 4股票)**"})

    rows = []
    for i, r in enumerate(rankings):
        medal = ["🥇", "🥈", "🥉"][i] if i < 3 else f" {i+1}."
        ret_emoji = "📈" if r["ret_pct"] >= 0 else "📉"
        ret_str = f"+{r['ret_pct']:.1f}%" if r["ret_pct"] >= 0 else f"{r['ret_pct']:.1f}%"
        rows.append(
            f"{medal} **{r['name']}** G{r['gen']}\n"
            f"    {ret_emoji} {ret_str} | ${r['total']:,.0f} | "
            f"{r['trades']} trades | WR {r['wr']:.0f}%\n"
            f"    持仓: {r['holdings']}\n"
            f"    _{r['desc']}_"
        )

    if rows:
        elements.append({"tag": "markdown", "content": "\n".join(rows)})
    else:
        elements.append({"tag": "markdown", "content": "_暂无参赛策略_"})

    elements.append({"tag": "hr"})

    # Eliminations
    if today_elims:
        elim_lines = ["**❌ 今日淘汰:**"]
        for e in today_elims:
            analysis = json.loads(e["failure_analysis"]) if isinstance(e["failure_analysis"], str) else e["failure_analysis"]
            elim_lines.append(f"  ❌ {e['name']} ({e['return_pct']:+.1f}%) — {analysis.get('summary', '')}")
        elements.append({"tag": "markdown", "content": "\n".join(elim_lines)})

    elements.append({
        "tag": "note",
        "elements": [{
            "tag": "plain_text",
            "content": (
                f"选手: {len(rankings)} | 赛道: {', '.join(symbols)} | "
                f"轮次: {round_id or 'N/A'} | LLM遗传进化 v4"
            ),
        }],
    })

    card = {"header": header, "elements": elements}
    result = _send_card(chat_id, card)
    print(f"Card sent: {result}")


if __name__ == "__main__":
    send_arena_report()
