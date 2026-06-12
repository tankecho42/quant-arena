# 修复模拟盘融资问题 — 3个 BUG

## 背景
模拟盘 paper_trader.py 存在 3 个 BUG，导致融资交易（借钱炒股）。必须严格只用实际现金购买力。

## BUG 1: get_max_buy_qty() CLI 参数顺序错误 + 解析格式错误

**文件**: `paper_trader.py` L359-374

**问题**:
1. CLI 参数顺序错误: `["longbridge", "max-qty", "--format", "json", "buy", f"{symbol}.US"]`
2. 解析格式错误: `data.get("max_quantity", 0)` — 但实际返回数组格式

**Longbridge 正确 CLI**: `longbridge max-qty SYMBOL.US --side buy --format json`

**实际返回格式**:
```json
[
  {"field": "Symbol", "value": "MU.US"},
  {"field": "Cash Max Qty", "value": "36"},
  {"field": "Margin Max Qty", "value": "453"}
]
```

**修复方案**:
```python
def get_max_buy_qty(self, symbol: str) -> int:
    """Ask longbridge for the max buyable quantity (cash only, no margin)."""
    try:
        raw = subprocess.run(
            ["longbridge", "max-qty", f"{symbol}.US", "--side", "buy", "--format", "json"],
            capture_output=True, text=True, timeout=10,
        )
        if raw.returncode != 0:
            return 0
        # Parse _lb_json_parse helper already exists for handling LB prepended text
        stdout = raw.stdout.strip()
        # LB may prepend status text before JSON
        json_start = stdout.find("[")
        if json_start < 0:
            json_start = stdout.find("{")
        if json_start < 0:
            return 0
        data = json.loads(stdout[json_start:])
        
        # Response format: [{"field":"Cash Max Qty","value":"36"}, {"field":"Margin Max Qty","value":"453"}]
        if isinstance(data, list):
            for item in data:
                if item.get("field") == "Cash Max Qty":
                    return int(float(item.get("value", 0)))
            return 0  # Fallback: no cash qty found
        elif isinstance(data, dict):
            return int(float(data.get("max_quantity", data.get("cash_max_qty", 0))))
        return 0
    except Exception as e:
        logger.warning(f"Failed to get max qty for {symbol}: {e}")
        return 0
```

## BUG 2: total_cash 包含融资额度

**文件**: `paper_trader.py` L576-579

**问题**: `total_cash = float(assets.get("total_cash", 0))` 
Longbridge `total_cash` 包含融资额度。真实可用现金是 `cash_infos[0].available_cash`（仅USD）。

**Longbridge assets 返回**:
```json
{
  "total_cash": "118186.23",        // 含融资
  "buy_power": "116714.43",         // 含融资  
  "cash_infos": [
    {
      "available_cash": "26935.14", // ← 真实 USD 可用现金
      "currency": "USD",
      "frozen_cash": "1471.90",
      "settling_cash": "-70479.83"
    }
  ]
}
```

**修复方案**: 在 `process_paper_signals()` 方法中（约L576-579），改为提取 available_cash:

```python
# Get account state
assets = self.get_account_assets()
positions = self._reconcile_positions()

# Use ACTUAL available cash (not total_cash which includes margin/financing)
cash_infos = assets.get("cash_infos", [])
available_cash = 0.0
for ci in cash_infos:
    if ci.get("currency") == "USD":
        available_cash = float(ci.get("available_cash", 0))
        break
# Fallback: if available_cash is 0 or not found, use total_cash * 0.5 as conservative estimate
if available_cash <= 0:
    available_cash = float(assets.get("total_cash", 0)) * 0.5
total_cash = available_cash
net_assets = float(assets.get("net_assets", 0))
```

## BUG 3: ctx.cash 传了含融资的 total_cash 给策略

**文件**: `paper_trader.py` 约L708

**问题**: `ctx = StrategyContext(..., cash=total_cash, ...)`
如果 BUG2 修复了，这里的 `total_cash` 变量已经是 `available_cash`，自然就对了。

**无需额外修改** — 只要 BUG2 修好，`total_cash` 变量就已经是真实可用现金。

## 额外: max_qty_by_cash 也需要用 available_cash

**文件**: `paper_trader.py` 约L763

```python
max_qty_by_cash = int(total_cash * 0.95 / current_price)
```

同 BUG3，只要 `total_cash` 变量已经是真实可用现金，这里自动正确。

## 验证步骤

修改完后，重启服务 `sudo systemctl restart tankecho-quant-arena`，然后:
1. `curl -s http://localhost:30012/api/paper/status` — 确认运行正常
2. 观察日志 `journalctl -u tankecho-quant-arena -f` — 看买入量是否合理
3. 如果 available_cash=$27K，WDC@$478 → 最多买约 53sh（0.95系数），但受30%限制 → 约16sh
4. 确认不再出现融资交易

## 注意事项
- `_lb_json_parse()` 方法已存在于 L43，可以复用来处理 LB 的 JSON 输出
- 不要改 `get_account_assets()` 的返回格式（其他地方也在用）
- 只改 `process_paper_signals()` 里 `total_cash` 的取值逻辑
- 保留 `net_assets` 用原始的 `assets.get("net_assets")`（净值不受融资影响）
