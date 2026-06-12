"""Shared fee calculation for US stock trades.

Used by both Arena contestants (simulated) and PaperTrader (real LB orders).
Commission is WAIVED (Tank's account has zero commission).
"""

def estimate_trade_fee(side: str, qty: float, price: float) -> dict:
    """Estimate US stock trading fees per order.
    
    Fee schedule (Longbridge US stocks, commission WAIVED):
    - Commission: $0 (WAIVED)
    - Platform fee: $0.005/share, min $1.00
    - External handling: $0.003/share
    - SEC fee: 0.0000278 × trade value (sell only)
    - TAF fee: $0.000166/share (sell only)
    
    Returns: {commission, platform_fee, sec_fee, taf_fee, handling_fee, total}
    All values in USD.
    """
    trade_value = qty * price

    # Commission: WAIVED
    commission = 0.0
    # Platform fee: $0.005/share, min $1.00
    platform_fee = max(qty * 0.005, 1.00)
    # External handling fee: $0.003/share
    handling_fee = qty * 0.003

    sec_fee = 0.0
    taf_fee = 0.0
    if side == "sell":
        # SEC fee: 0.0000278 * trade value (sell only)
        sec_fee = trade_value * 0.0000278
        # TAF fee: $0.000166/share (sell only)
        taf_fee = qty * 0.000166

    total = commission + platform_fee + handling_fee + sec_fee + taf_fee
    return {
        "commission": round(commission, 4),
        "platform_fee": round(platform_fee, 4),
        "sec_fee": round(sec_fee, 4),
        "taf_fee": round(taf_fee, 4),
        "handling_fee": round(handling_fee, 4),
        "total": round(total, 4),
    }


def estimate_fee_total(side: str, qty: float, price: float) -> float:
    """Quick helper: return just the total fee amount."""
    return estimate_trade_fee(side, qty, price)["total"]


# Fee schedule description for LLM strategy prompts
FEE_SCHEDULE_DESCRIPTION = """\
Trading fee schedule (Longbridge US stocks, commission WAIVED):
- Commission: $0 (WAIVED)
- Platform fee: $0.005/share, minimum $1.00 per order
- External handling: $0.003/share
- SEC fee (sell only): 0.0000278 × trade value
- TAF fee (sell only): $0.000166/share
- Example: Buy 10 shares @ $100 = ~$1.03 fee; Sell 10 shares @ $100 = ~$1.06 fee
- Approximate round-trip cost: ~$2.10 per 10 shares (0.2% on $1000), scales with qty
- Key insight: Minimum platform fee ($1) means trading very small lots (1-3 shares) is expensive proportionally
"""
