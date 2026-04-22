"""Contestant name generator — generates cool random names for arena contestants."""

import random

# Backup name parts if Faker is slow/unavailable
_PREFIXES = [
    "Alpha", "Blaze", "Cipher", "Drift", "Echo", "Flux", "Ghost", "Hyper",
    "Iron", "Jade", "Knight", "Lunar", "Mystic", "Nova", "Omega", "Prism",
    "Quantum", "Raven", "Shadow", "Titan", "Ultra", "Vector", "Wolf", "Xenon",
    "Zen", "Apex", "Bolt", "Crux", "Dusk", "Ember", "Frost", "Gale",
]

_SUFFIXES = [
    "Trader", "Bot", "Fund", "Alpha", "Prime", "Core", "Edge", "Mind",
    "Logic", "Wave", "Signal", "Pulse", "Star", "Force", "Logic", "Shift",
    "Arb", "Flow", "Mesh", "Link", "Node", "Path", "Grid", "Forge",
    "Hawk", "Fox", "Viper", "Bear", "Bull", "Lynx", "Falcon", "Tiger",
]

_PREGEN_NAMES = [
    "DeepQuant", "NeuralEdge", "SigmaFlow", "PricePhantom", "TrendWhisper",
    "VolHunter", "MomentumKing", "ReversalGhost", "AlphaPulse", "BetaStorm",
    "GammaScalp", "DeltaDrift", "EpsilonEdge", "ZetaWave", "ThetaCrux",
    "KappaFusion", "LambdaPrime", "SigmaArb", "OmegaVault", "IotaGrid",
    "TitanX", "NebulaFund", "PhoenixRise", "ShadowBot", "VortexTrader",
]


def generate_name(seed: int = None) -> str:
    """Generate a random contestant name.

    Tries Faker first for more variety, falls back to built-in lists.
    """
    if seed is not None:
        random.seed(seed)

    # Try Faker
    try:
        from faker import Faker
        fake = Faker()
        # Generate a cool-sounding name
        style = random.randint(0, 3)
        if style == 0:
            return f"{fake.first_name()}{random.choice(['Alpha', 'Bot', 'Fund', 'Trader', 'Quant'])}"
        elif style == 1:
            return f"{random.choice(_PREFIXES)}{fake.last_name()}"
        elif style == 2:
            return random.choice(_PREGEN_NAMES)
        else:
            return f"{random.choice(_PREFIXES)}{random.choice(_SUFFIXES)}{random.randint(1, 99)}"
    except ImportError:
        pass

    # Fallback
    return f"{random.choice(_PREFIXES)}{random.choice(_SUFFIXES)}{random.randint(1, 99)}"


def generate_unique_name(existing_names: set[str]) -> str:
    """Generate a name that doesn't collide with existing names."""
    for _ in range(100):
        name = generate_name()
        if name not in existing_names:
            return name
    # Fallback with uuid
    import uuid
    return f"Bot{uuid.uuid4().hex[:6]}"
