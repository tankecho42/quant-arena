"""Strategy templates — parameter ranges for each strategy type.

v3: Added universal evolution parameters:
  - cooldown_ticks: optional per-strategy cooldown after trades
  - sensitivity: per-session sensitivity multiplier (lower = more reactive)
  - max_position_pct: max % of portfolio in a single position
"""

# Universal params added to ALL strategy types
_UNIVERSAL_PARAMS = {
    "cooldown_ticks": {
        "min": 0, "max": 12, "type": "int",
        "_comment": "Ticks to wait after trade before next action. 0=no cooldown",
    },
    "sensitivity": {
        "min": 0.5, "max": 2.0, "type": "float",
        "_comment": "Global sensitivity multiplier. Lower=more reactive.",
    },
    "max_position_pct": {
        "min": 0.20, "max": 0.80, "type": "float",
        "_comment": "Max % of portfolio value allowed in one position",
    },
}

STRATEGY_TEMPLATES = {
    "momentum": {
        "params": {
            "lookback":        {"min": 3,  "max": 30,  "type": "int"},
            "buy_threshold":   {"min": 0.01, "max": 0.10, "type": "float"},
            "take_profit":     {"min": 0.05, "max": 0.30, "type": "float"},
            "stop_loss":       {"min": -0.15, "max": -0.02, "type": "float"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "ma_cross": {
        "params": {
            "short_period":    {"min": 3,  "max": 15,  "type": "int"},
            "long_period":     {"min": 15, "max": 60,  "type": "int"},
            "confirmation_bars": {"min": 1, "max": 6, "type": "int",
                                  "_comment": "Bars short_ma must stay above long_ma before BUY"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "mean_reversion": {
        "params": {
            "lookback":        {"min": 10, "max": 40,  "type": "int"},
            "std_threshold":   {"min": 0.8, "max": 3.0, "type": "float"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "rsi": {
        "params": {
            "period":          {"min": 7,  "max": 21,  "type": "int"},
            "oversold":        {"min": 20, "max": 40,  "type": "float"},
            "overbought":      {"min": 60, "max": 85,  "type": "float"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "macd": {
        "params": {
            "fast_period":     {"min": 5,  "max": 15,  "type": "int"},
            "slow_period":     {"min": 20, "max": 35,  "type": "int"},
            "signal_period":   {"min": 5,  "max": 15,  "type": "int"},
            "histogram_threshold": {"min": 0.0, "max": 0.5, "type": "float",
                                    "_comment": "MACD histogram must exceed this to trigger"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "bollinger": {
        "params": {
            "period":          {"min": 10, "max": 30,  "type": "int"},
            "num_std":         {"min": 1.0, "max": 3.0, "type": "float"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "breakout": {
        "params": {
            "breakout_period": {"min": 10, "max": 40,  "type": "int"},
            "breakout_margin": {"min": 0.001, "max": 0.02, "type": "float",
                                "_comment": "Price must exceed high/low by this % to trigger"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
    "trend_follow": {
        "params": {
            "ma_period":       {"min": 10, "max": 50,  "type": "int"},
            "atr_period":      {"min": 5,  "max": 20,  "type": "int",
                                "_comment": "ATR for trend strength confirmation"},
            "atr_multiplier":  {"min": 0.5, "max": 2.0, "type": "float",
                                "_comment": "Price must be MA ± ATR*mult to confirm"},
            "position_pct":    {"min": 0.10, "max": 0.40, "type": "float"},
        },
    },
}

# Inject universal params into all templates
for _tpl in STRATEGY_TEMPLATES.values():
    for _key, _spec in _UNIVERSAL_PARAMS.items():
        if _key not in _tpl["params"]:
            _tpl["params"][_key] = dict(_spec)

ALL_TYPES = list(STRATEGY_TEMPLATES.keys())
