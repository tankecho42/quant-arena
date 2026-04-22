"""TankEcho Quant Arena — entry point."""

import sys
import yaml
import logging
import asyncio
from pathlib import Path

from arena import ArenaEngine
from api import app, set_engine

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)


def load_config() -> dict:
    with open(Path(__file__).parent / "config.yaml") as f:
        return yaml.safe_load(f)


def main():
    config = load_config()

    if len(sys.argv) > 1 and sys.argv[1] == "backtest":
        # Quick backtest mode — test one random genome
        from strategies.generator import random_genome
        from backtest import run_backtest
        from data_feed import DataFeed

        feed = DataFeed(proxy=config.get("proxy"))
        genome = random_genome(sys.argv[2] if len(sys.argv) > 2 else None)
        print(f"Testing: {genome}")
        result = run_backtest(
            genome, config["symbols"],
            config.get("arena", {}).get("backtest_days", 90),
            config.get("initial_capital", 20000),
            feed,
        )
        print(f"Result: return={result['return_pct']:+.2%}, trades={result['trades']}, "
              f"win_rate={result['win_rate']:.1%}, sharpe={result['sharpe']:.2f}")
        return

    engine = ArenaEngine(config)
    engine.initialize()
    set_engine(engine)

    import uvicorn
    from threading import Thread

    Thread(target=lambda: asyncio.run(engine.run()), daemon=True).start()

    api_cfg = config.get("api", {})
    uvicorn.run(app, host=api_cfg.get("host", "0.0.0.0"), port=api_cfg.get("port", 30012))


if __name__ == "__main__":
    main()
