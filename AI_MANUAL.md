# TankEcho 策略竞技场

## 概述
策略竞技场 — 8种策略类型，10个策略并行竞争，7天一轮淘汰/进化。

## 端口
- 30012 (FastAPI)

## API
- `GET /api/status` — 竞技场状态 + 排行榜
- `GET /api/rankings` — 排行榜
- `GET /api/rounds` — 历史轮次
- `GET /api/eliminations` — 淘汰历史
- `POST /api/evaluate` — 手动触发评比
- `POST /api/force-evolve` — 强制进化

## 策略类型
momentum, ma_cross, mean_reversion, rsi, macd, bollinger, breakout, trend_follow

## 进化机制
- 每7天评比一次，负收益策略淘汰
- 从幸存策略突变/交叉生成新策略
- 新策略必须回测正收益才能进入竞技场
- 始终保持10个策略并行

## 关键文件
- `arena.py` — 核心引擎
- `backtest.py` — 回测
- `strategies/all_strategies.py` — 8种策略实现
- `strategies/templates.py` — 参数范围
- `strategies/generator.py` — 进化引擎
- `report.py` — 飞书报告

## systemd
`tankecho-quant-arena.service`

## Python环境
`venv/` (Python 3.13)
