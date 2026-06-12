# 策略竞技场 全面审计报告
> 生成时间：2026-05-15 01:05 | 项目：tankecho-quant-arena

---

## 📊 问题汇总

| 严重级别 | 后端 | 前端 | 合计 |
|---------|------|------|------|
| 🔴 Critical | 3 | 3 | **6** |
| 🟠 Major | 12 | 8 | **20** |
| 🟡 Minor | 11 | 10 | **21** |
| 🔵 Nit | 8 | 9 | **17** |
| **总计** | **34** | **30** | **64** |

---

## 🔴 Critical — 必须立即修复

### 后端

#### C1. `exec()` 无沙箱执行 LLM 代码
- **位置**: `strategies/strategy_context.py:135`
- **问题**: `load_strategy_from_source()` 用 `exec(full_code, namespace)` 直接执行 LLM 生成的策略代码，黑名单可被绕过
- **影响**: 恶意/有bug的代码可删除文件、泄露环境变量、网络攻击
- **修复**: `__builtins__ = {}` 白名单模式 + RestrictedPython

#### C2. API 完全无认证
- **位置**: `api.py` 所有 POST/PUT/PATCH 端点
- **问题**: 任何人可停止引擎、修改摩擦参数、激活模拟盘、改风控参数
- **修复**: 添加 API Key 或 Basic Auth 中间件

#### C3. SQLite 并发竞态
- **位置**: `arena.py:470-546` (process_tick)
- **问题**: 10选手×4股票 = 40+次独立DB事务，无原子性保证
- **修复**: 合并单个 process_tick 为一个事务

### 前端

#### S1. XSS — innerHTML 未转义
- **位置**: 行 1016, 1434, 1459, 2392
- **问题**: 选手名称、聊天消息、股票名称直接 innerHTML 插入
- **修复**: 统一使用已有的 `escapeHtml()` 函数

#### S2. `toFixed()` 在 undefined 崩溃 → 模拟盘白屏
- **位置**: 行 2003-2010
- **问题**: `h.pnl_pct.toFixed(1)` 等调用，后端缺字段时直接 TypeError
- **修复**: `(h.pnl_pct || 0).toFixed(1)`

#### S3. `.time-btn` 全局选择器误伤
- **位置**: 行 1083, 1202
- **问题**: `querySelectorAll('.time-btn')` 影响页面上所有按钮（轮次、MA、时间范围）
- **修复**: 限定到 `.chart-toolbar` 范围内

---

## 🟠 Major — 本周应修复

### 后端

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| M1 | **时区不一致** — `datetime('now','localtime')` vs Python CST | db.py:553 | 每日交易计数错误 → 风控失效 |
| M2 | **`get_today_start_snapshots` SQL错误** — `HAVING id=MIN(id)` 语义错误 | db.py:445 | today_return_pct 计算错误 |
| M3 | **`_maybe_chat` AttributeError** — `x.return_pct` 属性不存在 | arena.py:590 | 聊天排名上下文为空 |
| M4 | **N+1 查询** — `get_status()` 10次全量交易扫描 | arena.py:932 | API 响应慢 |
| M5 | **嵌套循环重复查询** — 10×4=40次 `get_trades` | arena.py:481 | tick 处理慢 |
| M6 | **FIFO 全量扫描** — 每次调用遍历2000条交易 | paper_trader.py:151 | 高频瓶颈 |
| M7 | **FIFO realized PnL 全量扫描** | paper_trader.py:186 | API 响应慢 |
| M8 | **paper_status 触发 4-8 个 subprocess** | api.py:493-620 | 响应>1秒 |
| M9 | **无数据库索引** — 全部查询走全表扫描 | db.py CREATE TABLE | 数据增长后性能线性退化 |
| M10 | **风控参数不持久化** — 重启丢失 | api.py:757 | 重启后恢复默认 |
| M11 | **列表遍历中修改** | arena.py:812 | 低风险竞态 |
| M12 | **冠军评估用 avg_cost 而非市价** | paper_trader.py:260 | 可能选错冠军 |

### 前端

| # | 问题 | 位置 | 影响 |
|---|------|------|------|
| S2-01 | **8个 setInterval 无 visibility 检测** | 行 2561-2579 | 切Tab后持续消耗资源 |
| S2-02 | **loadStatus 无缓存** | 行 1535 | 15秒全量拉取排名 |
| S2-03 | **排名表 innerHTML 全量重建** | 行 996-1031 | 闪烁、hover中断 |
| S2-04 | **Chat去重基于时间戳** | 行 1511 | 可能重复消息 |
| S2-05 | **Tab 切换匹配不健壮** | 行 1892 | 用 textContent 匹配 |
| S2-06 | **ECharts 在 display:none 初始化** | 行 2037 | 图表宽度为0 |
| S2-07 | **按钮无加载/防抖状态** | 行 1584-1601 | 用户重复点击 |
| S2-08 | **formatRet(null) 显示 0%** | 行 840 | 误导用户 |

---

## 🟡 Minor — 可改进

### 后端

| # | 问题 | 位置 |
|---|------|------|
| m1 | 错误返回 HTTP 200 而非正确状态码 | api.py 全局 |
| m2 | 绕过 `_conn()` 直接 `sqlite3.connect` | api.py:159,200,324 |
| m3 | 全局缓存非线程安全 | api.py:18-20 |
| m4 | win_rate 排除 pnl=0 但显示为 0% | api.py:252 |
| m5 | LTTB 降采样多 series 索引合并不理想 | api.py:99-130 |
| m6 | curves 无 round_id 时加载全量数据 | api.py:346 |
| m7 | `_verify_fill` 超时不取消订单 | paper_trader.py:431 |
| m8 | 浮点精度累积误差 | arena.py:96 |
| m9 | `_daily_evaluate` 重复 get_trades | arena.py:686 |
| m10 | `save_tick_prices` 逐条 INSERT | db.py:398 |
| m11 | `count_recent_messages` Python端过滤 | arena.py:567 |

### 前端

| # | 问题 | 位置 |
|---|------|------|
| S3-01 | 15列排名表移动端不可用 | 行 443-460 |
| S3-02 | Modal 打开时背景可滚动 | 行 159 |
| S3-03 | 聊天时间无绝对时间 hover | 行 1411 |
| S3-04 | 模拟盘翻页不滚到顶部 | 行 2186 |
| S3-05 | 股票搜索无 debounce | 行 2404 |
| S3-06 | K线 tab 股票硬编码 | 行 536-539 |
| S3-07 | Paper trades 拉200条只显示20条 | 行 2125,1912 |
| S3-08 | `.friction-body.open` CSS 从未使用 | 行 261 |
| S3-09 | `statBest` 取第一个而非真正最佳 | 行 934 |
| S3-10 | 无 `prefers-reduced-motion` | 行 20-22 |

---

## 🎯 修复优先级建议

### P0 — 立即修复（防崩溃/安全）
1. **S2**: `toFixed()` 崩溃 → 模拟盘白屏
2. **S3**: `.time-btn` 全局选择器
3. **M3**: `_maybe_chat` AttributeError
4. **C2**: API 认证（至少 localhost-only）

### P1 — 本周修复（数据正确性）
5. **M9**: 添加数据库索引
6. **M1/M2**: 时区 + SQL 修复
7. **M5**: 嵌套循环重复查询优化
8. **S2-05**: Tab 切换用 data-tab 属性
9. **S2-06**: ECharts 初始化时机

### P2 — 下周修复（性能）
10. **M6/M7**: FIFO 缓存
11. **M4**: status API 优化
12. **M8**: 减少 subprocess 调用
13. **M10**: 风控参数持久化
14. **S2-01**: visibility 检测

### P3 — 迭代优化
15. **C1**: exec 沙箱
16. **C3**: 事务合并
17. **S1**: XSS 全面修复
18. 所有 Minor/Nit
