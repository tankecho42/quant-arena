"""Strategy generator — random generation, mutation, and crossover.

v3: Handles universal params (cooldown_ticks, sensitivity, max_position_pct).
    sensitivity can evolve as flat number or per-session dict.
"""

import random
import copy
import logging
from strategies.templates import STRATEGY_TEMPLATES, ALL_TYPES
from strategies.all_strategies import create_strategy

logger = logging.getLogger(__name__)

# Keys that are universal (injected into all templates)
UNIVERSAL_KEYS = {"cooldown_ticks", "sensitivity", "max_position_pct"}

# Market sessions for per-session sensitivity
_SESSIONS = ("pre_market", "regular", "post_market")


def _random_param(spec: dict):
    """Generate a random value for a parameter spec."""
    if spec["type"] == "int":
        return random.randint(spec["min"], spec["max"])
    else:
        return round(random.uniform(spec["min"], spec["max"]), 4)


def _random_sensitivity() -> dict:
    """Generate per-session sensitivity dict.

    Each session gets a random multiplier (0.5–2.0).
    Lower = more reactive. This allows strategies to evolve different
    sensitivity for pre-market vs regular vs post-market.
    """
    sens = {}
    base = round(random.uniform(0.5, 2.0), 2)
    sens["default"] = base
    for session in _SESSIONS:
        # Each session varies ±30% from base
        sens[session] = round(base * random.uniform(0.7, 1.3), 2)
    return sens


def random_genome(strategy_type: str = None) -> dict:
    """Generate a completely random strategy genome."""
    stype = strategy_type or random.choice(ALL_TYPES)
    template = STRATEGY_TEMPLATES[stype]
    params = {}

    for k, spec in template["params"].items():
        if k == "sensitivity":
            params[k] = _random_sensitivity()
        else:
            params[k] = _random_param(spec)

    # Ensure ma_cross short < long
    if stype == "ma_cross":
        if params["short_period"] >= params["long_period"]:
            params["short_period"], params["long_period"] = \
                params["long_period"], params["short_period"]

    return {"type": stype, "params": params}


def mutate(genome: dict, mutation_rate: float = 0.3) -> dict:
    """Mutate a genome by randomly adjusting some parameters."""
    g = copy.deepcopy(genome)
    stype = g["type"]
    template = STRATEGY_TEMPLATES[stype]

    # Decide how many params to mutate (1 to all)
    param_keys = list(template["params"].keys())
    n_mutate = max(1, int(len(param_keys) * mutation_rate))
    to_mutate = random.sample(param_keys, min(n_mutate, len(param_keys)))

    for key in to_mutate:
        if key == "sensitivity":
            # Mutate sensitivity: either regenerate or tweak existing
            if random.random() < 0.3:
                g["params"][key] = _random_sensitivity()
            else:
                # Tweak each session's value
                sens = g["params"].get("sensitivity", {"default": 1.0})
                if isinstance(sens, dict):
                    for sk in list(sens.keys()):
                        sens[sk] = round(
                            max(0.3, min(3.0, sens[sk] + random.gauss(0, 0.2))), 2
                        )
                else:
                    g["params"][key] = _random_sensitivity()
            continue

        spec = template["params"][key]
        current = g["params"].get(key, (spec["min"] + spec["max"]) / 2)

        # Gaussian mutation centered on current value
        if spec["type"] == "int":
            delta = max(1, int((spec["max"] - spec["min"]) * 0.2))
            new_val = current + random.randint(-delta, delta)
            new_val = max(spec["min"], min(spec["max"], new_val))
        else:
            delta = (spec["max"] - spec["min"]) * 0.2
            new_val = current + random.gauss(0, delta)
            new_val = max(spec["min"], min(spec["max"], new_val))
            new_val = round(new_val, 4)

        g["params"][key] = new_val

    # Fix constraints
    if stype == "ma_cross":
        if g["params"]["short_period"] >= g["params"]["long_period"]:
            g["params"]["short_period"], g["params"]["long_period"] = \
                g["params"]["long_period"], g["params"]["short_period"]

    return g


def crossover(parent1: dict, parent2: dict) -> dict:
    """Create a child genome by combining two parents."""
    # Pick one parent's type
    child_type = random.choice([parent1["type"], parent2["type"]])
    template = STRATEGY_TEMPLATES[child_type]

    # For each param, randomly pick from either parent (if same type) or random
    params = {}
    for key, spec in template["params"].items():
        if key == "sensitivity":
            # Blend sensitivity dicts or pick from parent
            s1 = parent1.get("params", {}).get("sensitivity", {"default": 1.0})
            s2 = parent2.get("params", {}).get("sensitivity", {"default": 1.0})
            if isinstance(s1, dict) and isinstance(s2, dict):
                blended = {}
                all_keys = set(list(s1.keys()) + list(s2.keys()))
                for sk in all_keys:
                    v1 = s1.get(sk, 1.0)
                    v2 = s2.get(sk, 1.0)
                    blended[sk] = round(random.uniform(v1, v2), 2)
                params[key] = blended
            else:
                params[key] = random.choice([s1, s2])
            continue

        sources = []
        if parent1["type"] == child_type and key in parent1["params"]:
            sources.append(parent1["params"][key])
        if parent2["type"] == child_type and key in parent2["params"]:
            sources.append(parent2["params"][key])
        if sources:
            params[key] = random.choice(sources)
        else:
            params[key] = _random_param(spec)

    # Fix constraints
    if child_type == "ma_cross":
        if params["short_period"] >= params["long_period"]:
            params["short_period"], params["long_period"] = \
                params["long_period"], params["short_period"]

    return {"type": child_type, "params": params}


def generate_diverse_set(n: int) -> list[dict]:
    """Generate n diverse strategy genomes — at least one of each type."""
    genomes = []

    # First pass: one of each type
    types = list(ALL_TYPES)
    random.shuffle(types)
    for stype in types:
        genomes.append(random_genome(stype))

    # Fill remaining with random
    while len(genomes) < n:
        genomes.append(random_genome())

    return genomes[:n]


def generate_successor(
    survivors: list[dict],
    eliminated_analysis: list[dict] = None,
    max_attempts: int = 100,
    backtest_fn=None,
    symbols: list = None,
    backtest_days: int = 90,
    initial_capital: float = 20000,
) -> dict | None:
    """Generate a new strategy that passes backtest validation.

    Tries multiple approaches:
    1. Mutate a survivor
    2. Crossover two survivors
    3. Learn from elimination analysis (avoid failed patterns)
    4. Random generation

    Returns genome dict if backtest positive, else None.
    """
    for attempt in range(max_attempts):
        r = random.random()

        if survivors and r < 0.4:
            # Mutate a survivor
            parent = random.choice(survivors)
            genome = mutate(parent)
        elif len(survivors) >= 2 and r < 0.7:
            # Crossover two survivors
            p1, p2 = random.sample(survivors, 2)
            genome = crossover(p1, p2)
        else:
            # Random
            genome = random_genome()

        # Validate via backtest
        if backtest_fn:
            try:
                result = backtest_fn(genome, symbols, backtest_days, initial_capital)
                if result["return_pct"] > 0:
                    logger.info(
                        f"Generated valid {genome['type']} (attempt {attempt+1}): "
                        f"return={result['return_pct']:.1%}, trades={result['trades']}"
                    )
                    return genome
            except Exception as e:
                logger.debug(f"Backtest failed for candidate: {e}")
                continue

    logger.warning(f"Failed to generate valid strategy after {max_attempts} attempts")
    return None
