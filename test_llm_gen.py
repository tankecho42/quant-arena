#!/usr/bin/env python3
"""Quick test: generate one strategy via GLM."""
import sys, os
sys.path.insert(0, os.path.dirname(__file__))

from strategies.llm_generator import generate_random_strategy
from strategies.strategy_context import load_strategy_from_source, StrategyContext, Signal

print("Generating strategy via GLM...")
result = generate_random_strategy()

if result:
    print(f"\n=== Description: {result['description']} ===\n")
    print(result['source_code'])
    print()

    # Test it
    s = load_strategy_from_source(result['source_code'])
    ctx = StrategyContext(
        symbol="MU", current_price=450.0,
        price_history=[440 + i * 0.5 for i in range(30)],
        market_session="regular", cash=20000,
        holdings_qty=0, portfolio_value=20000,
        total_trades=0, win_rate=0,
    )
    sig = s.evaluate(ctx)
    qty = s.position_size(ctx)
    print(f"Signal: {sig.value}, Qty: {qty}")
    print("\n✓ Strategy generated and tested successfully")
else:
    print("✗ Failed to generate strategy")
