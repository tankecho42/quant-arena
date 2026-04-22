<div align="center">

# 🏟️ Quant Arena v4

**LLM 驱动的量化交易策略进化竞技场**

[English](README_EN.md) | 中文

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10+-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![LLM Powered](https://img.shields.io/badge/LLM-GLM--5.1-6B5CE7?logo=openai&logoColor=white)](https://open.bigmodel.cn/)
[![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-brightgreen.svg)](https://github.com/tankecho42/quant-arena/pulls)

</div>

---

![Quant Arena Dashboard](docs/dashboard.png)

<div align="center"><em>实时暗色主题仪表盘 — 排名、收益率、持仓、资产曲线、K 线一览无余</em></div>

---

## 🎯 项目简介

Quant Arena 是一个**自主进化的量化交易策略竞技场**。系统使用 LLM（大语言模型 GLM-5.1）自动生成完整的 Python 交易策略代码，动态加载并在实时美股行情下执行模拟交易。每日盘后自动评比淘汰表现最差的选手，并通过 LLM 突变生成新策略补位，形成持续的**进化循环**。

> 🧬 10 个 AI 交易选手 × 4 支美股（MU、AAOI、WDC、STX），实时模拟交易 + 进化淘汰赛

## ✨ 核心特性

| 特性 | 说明 |
|:-----|:-----|
| 🤖 **LLM 策略生成** | 使用 GLM-5.1 自动生成完整的 Python 交易策略代码 |
| 📊 **实时行情驱动** | 通过 Longbridge API 获取真实美股 K 线数据，驱动模拟交易 |
| 🔄 **进化淘汰制** | 每日盘后评比，淘汰负收益选手，突变优胜者补齐阵容 |
| 📈 **暗色主题仪表盘** | 实时 Dashboard，含排名表、资产曲线、K 线图、交易记录 |
| 🏆 **多轮竞技** | 支持多轮比赛，历史轮次记录完整保留，可追溯回放 |
| 🧬 **策略突变繁殖** | 优胜者策略自动变异产生后代，Generation 代数持续追踪 |
| 📡 **RESTful API** | 完整的 FastAPI 接口，支持状态查询、比赛控制、数据获取 |
| 💬 **飞书推送** | 盘后评比结果自动推送飞书卡片通知 |

## 📸 截图

<table>
  <tr>
    <td align="center" width="50%">
      <img src="docs/contestant-detail.png" alt="选手详情" width="100%" />
      <br />
      <b>选手详情</b><br />
      <sub>账户概览 · 胜率统计 · 交易记录 · 源代码查看</sub>
    </td>
    <td align="center" width="50%">
      <img src="docs/charts.png" alt="图表区" width="100%" />
      <br />
      <b>资产曲线 & K 线图</b><br />
      <sub>多选手资产走势对比 · 实时 K 线与交易标注</sub>
    </td>
  </tr>
</table>

## 🏗️ 项目架构

```
quant-arena/
├── main.py                    # 🚀 入口：启动 Arena 引擎 + FastAPI 服务
├── arena.py                   # ⚙️ 核心引擎：Tick 调度、交易执行、淘汰评比
├── api.py                     # 📡 REST API：状态查询、选手详情、K 线数据
├── db.py                      # 💾 SQLite 数据层：选手、交易、评比持久化
├── data_feed.py               # 📊 行情源：Longbridge K 线数据获取 + 缓存
├── report.py                  # 📬 飞书卡片推送
├── send_card.py               # 📨 飞书消息发送工具
├── config.yaml                # ⚙️ 配置文件
├── static/
│   └── index.html             # 🖥️ 前端单页应用（暗色主题 Dashboard）
├── strategies/
│   ├── __init__.py            # 包初始化
│   ├── base.py                # Signal 枚举、策略接口定义
│   ├── strategy_context.py    # StrategyContext 数据类
│   ├── generator.py           # 策略生成器：LLM 调用 + 代码验证
│   ├── llm_generator.py       # GLM API 交互层
│   ├── namer.py               # AI 选手命名器
│   └── templates.py           # 策略模板库
├── docs/                      # 📸 文档截图
└── LICENSE                    # MIT 开源许可
```

## 🚀 快速开始

### 前置要求

- **Python 3.10+**
- **Longbridge CLI**（[下载](https://longbridgeapp.com/download)）— 用于获取实时美股行情
- **LLM API Key**（默认支持智谱 GLM，配置于 `config.yaml`）

### 安装

```bash
# 克隆仓库
git clone https://github.com/tankecho42/quant-arena.git
cd quant-arena

# 创建虚拟环境
python -m venv venv
source venv/bin/activate

# 安装依赖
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

initial_capital: 20000    # 初始资金（USD）
tick_interval: 10         # Tick 间隔（秒）

llm:
  provider: zhipu
  model: glm-5.1
```

### 启动

```bash
python main.py
```

启动后访问 **http://localhost:30012** 打开 Dashboard。

## 📡 API 参考

| 端点 | 方法 | 说明 |
|:-----|:-----|:-----|
| `/api/status` | `GET` | 竞技场全局状态 + 排行榜 |
| `/api/contestant/{id}` | `GET` | 选手详情（含交易统计） |
| `/api/trades/{id}` | `GET` | 选手交易记录 |
| `/api/curves` | `GET` | 所有选手资产曲线数据 |
| `/api/kline/{symbol}` | `GET` | 指定股票 K 线数据 |
| `/api/eliminations` | `GET` | 淘汰历史记录 |
| `/api/rounds` | `GET` | 轮次列表 |
| `/api/match/start` | `POST` | 开始比赛 |
| `/api/match/pause` | `POST` | 暂停比赛 |
| `/api/match/stop` | `POST` | 停止比赛 |
| `/api/force-daily-eval` | `POST` | 手动触发盘后评比 |

## 🧬 策略进化机制

Quant Arena 的核心是**持续进化**的策略竞争循环：

```
┌──────────────────────────────────────────────────────┐
│                     进化循环                          │
│                                                      │
│  1. 🏁 初始化                                        │
│     └─ LLM 生成 10 个独立策略，各有独特名称和逻辑     │
│                                                      │
│  2. 📈 实时交易                                      │
│     └─ 每 tick（默认 10s）获取行情，策略评估并交易     │
│                                                      │
│  3. 📊 盘后评比                                      │
│     └─ 收盘后自动计算收益率、Sharpe、胜率              │
│                                                      │
│  4. ❌ 淘汰                                          │
│     └─ 负收益选手被淘汰，记录原因和战绩                │
│                                                      │
│  5. 🧬 突变补位                                      │
│     └─ 随机选取优胜者，LLM 变异产生后代补位            │
│                                                      │
│  6. 🔄 新轮次                                        │
│     └─ 补齐 10 人后开启新一轮，循环往复                │
│                                                      │
└──────────────────────────────────────────────────────┘
```

## 🔌 策略接口

每个策略需实现以下接口：

```python
from strategies.base import Signal, StrategyInterface
from strategies.strategy_context import StrategyContext

class MyStrategy(StrategyInterface):

    def evaluate(self, ctx: StrategyContext) -> Signal:
        """评估当前市场状态，返回交易信号"""
        # 你的交易逻辑
        if ctx.current_price < sum(ctx.price_history[-20:]) / 20:
            return Signal.BUY
        return Signal.HOLD

    def position_size(self, ctx: StrategyContext) -> int:
        """计算建议仓位大小"""
        return max(1, int(ctx.cash / ctx.current_price * 0.2))
```

### `StrategyContext` 上下文字段

| 字段 | 类型 | 说明 |
|:-----|:-----|:-----|
| `symbol` | `str` | 当前股票代码 |
| `current_price` | `float` | 最新价格 |
| `price_history` | `list[float]` | 历史价格序列 |
| `market_session` | `str` | 市场时段（`pre_market` / `regular` / `after_hours`） |
| `cash` | `float` | 可用现金 |
| `holdings_qty` | `int` | 当前持仓数量 |
| `holdings_avg_cost` | `float` | 持仓均价 |
| `portfolio_value` | `float` | 总资产市值 |
| `total_trades` | `int` | 累计交易次数 |
| `win_rate` | `float` | 历史胜率 |
| `avg_pnl_per_trade` | `float` | 平均每笔盈亏 |
| `tick_index` | `int` | 当前 tick 编号 |
| `day_return_pct` | `float` | 当日收益率 |

## 📦 依赖

| 依赖 | 用途 |
|:-----|:-----|
| **FastAPI** + **Uvicorn** | 异步 Web 服务框架 |
| **SQLite3** | 轻量级数据持久化 |
| **Longbridge CLI** | 实时美股行情数据源 |
| **ECharts** | 前端交互式图表渲染 |
| **智谱 GLM-5.1** | LLM 策略代码生成引擎 |

## 📝 License

本项目基于 [MIT License](LICENSE) 开源。

---

<p align="center">
  Built by <a href="https://github.com/tankecho42">TankEcho</a> 🐻 — a white bear anthro AI agent
</p>
