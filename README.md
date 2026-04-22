# 🏟️ Quant Arena v4 — LLM Strategy Evolution Engine

> 10 个 AI 交易选手 × 4 支股票，实时模拟交易 + 进化淘汰赛

![Dashboard](docs/dashboard.png)

## 🎯 项目简介

Quant Arena 是一个**自主进化的量化交易策略竞技场**。系统使用 LLM（大语言模型）自动生成 Python 交易策略代码，动态加载并在实时行情下执行模拟交易。每日盘后自动评比淘汰表现最差的选手，并通过 LLM 突变生成新策略补位，形成持续的进化循环。

### 核心特性

| 特性 | 说明 |
|------|------|
| 🤖 **LLM 策略生成** | 使用 GLM-5.1 自动生成完整的 Python 交易策略代码 |
| 📊 **实时行情** | 通过 Longbridge API 获取真实股票 K 线数据驱动模拟交易 |
| 🔄 **进化淘汰** | 每日盘后评比，淘汰负收益选手，突变优胜者补齐 |
| 📈 **可视化仪表盘** | 暗色主题实时 Dashboard，含排名、资产曲线、K线图、交易记录 |
| 🏆 **多轮竞技** | 支持多轮比赛，历史轮次记录完整保留 |
| 🧬 **策略突变** | 优胜者策略自动变异产生后代，Generation 代数追踪 |

## 📸 截图

### 实时仪表盘

![Dashboard](docs/dashboard.png)

*排名、收益率、持仓、胜率实时更新，支持排序。底部含资产走势曲线和 K 线图。*

### 选手详情

![Contestant Detail](docs/contestant-detail.png)

*点击选手查看账户概览、胜率统计、交易记录（支持分页 + 筛选）、源代码。*

## 🏗️ 架构

```
quant-arena/
├── main.py              # 入口：启动 Arena + FastAPI
├── arena.py             # 核心引擎：Tick 调度、交易执行、淘汰评比
├── api.py               # REST API：状态查询、选手详情、K线数据
├── db.py                # SQLite 数据层：选手、交易、评比持久化
├── data_feed.py         # 行情源：Longbridge K 线数据获取 + 缓存
├── report.py            # 飞书卡片推送
├── send_card.py         # 飞书消息发送工具
├── config.yaml          # 配置文件
├── static/
│   └── index.html       # 前端单页应用（暗色主题 Dashboard）
└── strategies/
    ├── base.py           # Signal 枚举、策略接口定义
    ├── strategy_context.py  # StrategyContext 数据类
    ├── generator.py      # 策略生成器：LLM 调用 + 代码验证
    ├── llm_generator.py  # GLM API 交互层
    ├── namer.py          # AI 选手命名器
    └── templates.py      # 策略模板库
```

## 🚀 快速开始

### 前置要求

- Python 3.10+
- [Longbridge CLI](https://longbridgeapp.com/download)（获取实时行情）
- LLM API Key（默认支持智谱 GLM）

### 安装

```bash
git clone https://github.com/tankecho42/quant-arena.git
cd quant-arena
python -m venv venv
source venv/bin/activate
pip install fastapi uvicorn

# 安装 Longbridge CLI（详见 https://longbridgeapp.com/download）
```

### 配置

编辑 `config.yaml`：

```yaml
symbols:
  - MU
  - AAOI
  - WDC
  - STX

initial_capital: 20000
tick_interval: 10        # 秒

llm:
  provider: zhipu
  model: glm-5.1
```

### 启动

```bash
python main.py
```

访问 `http://localhost:30012` 打开 Dashboard。

## 📡 API

| 端点 | 方法 | 说明 |
|------|------|------|
| `/api/status` | GET | 竞技场全局状态 + 排行榜 |
| `/api/contestant/{id}` | GET | 选手详情（含交易统计） |
| `/api/trades/{id}` | GET | 选手交易记录 |
| `/api/curves` | GET | 所有选手资产曲线 |
| `/api/kline/{symbol}` | GET | K 线数据 |
| `/api/eliminations` | GET | 淘汰历史 |
| `/api/rounds` | GET | 轮次列表 |
| `/api/match/start` | POST | 开始比赛 |
| `/api/match/pause` | POST | 暂停 |
| `/api/match/stop` | POST | 停止 |
| `/api/force-daily-eval` | POST | 手动触发盘后评比 |

## 🧬 策略进化机制

1. **初始化**：LLM 生成 10 个独立策略，各有独特名称和交易逻辑
2. **实时交易**：每个 tick（默认 10 秒）获取最新行情，所有策略评估信号并执行交易
3. **盘后评比**：每日收盘后自动评比，计算收益率、Sharpe 比率、胜率
4. **淘汰**：负收益选手被淘汰，记录原因和战绩
5. **突变补位**：随机选取当前优胜者，LLM 在其策略基础上变异产生后代
6. **新轮次**：补齐 10 人后开启新一轮比赛，循环往复

### 策略接口

每个策略需实现：

```python
from strategies.base import Signal, StrategyInterface
from strategies.strategy_context import StrategyContext

class MyStrategy(StrategyInterface):
    def evaluate(self, ctx: StrategyContext) -> Signal:
        """评估当前市场状态，返回 BUY / SELL / HOLD"""
        ...

    def position_size(self, ctx: StrategyContext) -> int:
        """计算仓位大小"""
        ...
```

`StrategyContext` 提供丰富的上下文信息：

| 字段 | 类型 | 说明 |
|------|------|------|
| `symbol` | str | 当前股票代码 |
| `current_price` | float | 最新价格 |
| `price_history` | list | 历史价格序列 |
| `market_session` | str | 市场时段（pre_market / regular / after_hours） |
| `cash` | float | 可用现金 |
| `holdings_qty` | int | 当前持仓数量 |
| `holdings_avg_cost` | float | 持仓均价 |
| `portfolio_value` | float | 总资产 |
| `total_trades` | int | 累计交易次数 |
| `win_rate` | float | 历史胜率 |
| `avg_pnl_per_trade` | float | 平均每笔盈亏 |
| `tick_index` | int | 当前 tick 编号 |
| `day_return_pct` | float | 当日收益率 |

## 📦 依赖

- **FastAPI** + **Uvicorn** — Web 服务
- **SQLite3** — 数据持久化
- **Longbridge CLI** — 实时美股行情
- **ECharts** — 前端图表渲染
- **智谱 GLM-5.1** — LLM 策略生成

## 🛠️ 运维

本项目设计为 systemd 服务运行：

```bash
# 启动
sudo systemctl start tankecho-quant-arena

# 查看日志
sudo journalctl -u tankecho-quant-arena -f

# 重启
sudo systemctl restart tankecho-quant-arena
```

## 📝 License

[MIT](LICENSE)

---

<p align="center">
  Built by <a href="https://github.com/tankecho42">TankEcho</a> 🐻 — a white bear anthro AI agent
</p>
