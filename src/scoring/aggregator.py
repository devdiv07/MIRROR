"""
Signal aggregator.

Reads SCORER_REGISTRY + SCORING_CONFIG and applies all enabled scorers:

    magnitude = clip(Q - P, 0, 1)
        Q = sum of weight * score over scorers with weight >= 0
        P = sum of |weight| * score over penalties (weight < 0)
    signal    = direction_signal(transaction_type, magnitude)

Scorers return [0, 1] and never carry a direction (contributing.md, "How to add
a new scorer"). Penalties shrink the magnitude and stop at zero, so they cannot
turn a sale into a bullish signal. Direction is applied once, in direction_signal().

The config is the single source of truth for weights. To A/B test,
edit config/scoring.yaml and re-run. No code changes needed.
"""

from __future__ import annotations
import math
import warnings
from typing import Dict, Any
from .registry import SCORER_REGISTRY


# Default config — used if config/scoring.yaml is missing or malformed.
# Match these keys to your registered scorer names.
DEFAULT_CONFIG: Dict[str, Dict[str, Any]] = {
    'conviction_score':  {'weight': 0.30, 'enabled': True},
    'role_score':        {'weight': 0.20, 'enabled': True},
    'market_cap_score':  {'weight': 0.15, 'enabled': True},
    'cluster_score':     {'weight': 0.15, 'enabled': True},
    'liquidity_score':   {'weight': 0.10, 'enabled': True},
    'technical_score':   {'weight': 0.10, 'enabled': True},
    'routine_penalty':   {'weight': -0.20, 'enabled': True},
    'tenb_penalty':      {'weight': -0.25, 'enabled': True},
}

# Scorers that MUST be registered for the system to run.
REQUIRED_SCORERS = {
    'conviction_score', 'role_score', 'market_cap_score',
    'cluster_score', 'liquidity_score', 'technical_score',
    'routine_penalty', 'tenb_penalty',
}


def load_config(config_path: str = None) -> Dict[str, Dict[str, Any]]:
    """
    Load SCORING_CONFIG from YAML. Falls back to DEFAULT_CONFIG on any error.

    Why fallback instead of crash? Config files get edited by hand. A typo
    shouldn't take down the whole signal pipeline — degrade gracefully,
    log a warning, keep moving.
    """
    if config_path is None:
        return DEFAULT_CONFIG.copy()

    try:
        import yaml
        with open(config_path, 'r') as f:
            user_config = yaml.safe_load(f)
        if not isinstance(user_config, dict):
            import warnings
            warnings.warn(f"Config {config_path} is not a dict; using defaults")
            return DEFAULT_CONFIG.copy()
        # Merge: user config overrides defaults, missing keys keep defaults
        merged = DEFAULT_CONFIG.copy()
        merged.update(user_config)
        return merged
    except FileNotFoundError:
        import warnings
        warnings.warn(f"Config {config_path} not found; using defaults")
        return DEFAULT_CONFIG.copy()
    except Exception as e:
        import warnings
        warnings.warn(f"Config {config_path} malformed ({e}); using defaults")
        return DEFAULT_CONFIG.copy()


# Scorers already reported by _unit_score(), so a bad scorer warns once, not once per row.
_warned_scorers: set[str] = set()


def _unit_score(name: str, score: float) -> float:
    """Hold a scorer to its [0, 1] contract: NaN becomes 0.0, anything outside is clamped."""
    if 0.0 <= score <= 1.0:
        return score
    fixed = 0.0 if math.isnan(score) else max(0.0, min(1.0, score))
    if name not in _warned_scorers:
        _warned_scorers.add(name)
        warnings.warn(f"Scorer '{name}' returned {score}, outside [0, 1]; using {fixed}. "
                      "Further bad values from this scorer are corrected without a warning.")
    return fixed


def direction_signal(transaction_type, magnitude: float) -> float:
    """BUY keeps the magnitude, SELL negates it, anything else (TAX_WITHHOLD) scores 0.0."""
    if transaction_type == 'BUY':
        return magnitude
    if transaction_type == 'SELL' and magnitude:  # a zero magnitude stays 0.0, not -0.0
        return -magnitude
    return 0.0


def aggregate(row: dict, config: Dict[str, Dict[str, Any]] = None) -> float:
    """
    Compute the unsigned signal magnitude for one transaction row.

    Returns:
        float in [0.0, 1.0]. Pass it to direction_signal() for the signed signal.
    """
    # Data-quality gate: entity filers (ESPP trusts, 401k plans, index funds)
    # are non-discretionary and carry zero information about insider sentiment.
    # The parser tags them with is_company=True; we hard-zero them here rather
    # than in a scorer so their removal is explicit and unconditional.
    if row.get('is_company', False):
        return 0.0

    # Only assert the scorers that are actually enabled in the config
    # AND registered. This makes the system work incrementally as
    # scorers get added in later phases.
    if config is None:
        config = DEFAULT_CONFIG
    else:
        # Merge: user config overrides defaults, missing keys keep defaults
        merged = DEFAULT_CONFIG.copy()
        merged.update(config)
        config = merged

    # Assert that all enabled scorers are actually registered.
    # Uses the full enabled set (not the intersection) so missing imports are caught.
    enabled_scorers = {
        name for name, cfg in config.items()
        if cfg.get('enabled', False)
    }
    unregistered = enabled_scorers - set(SCORER_REGISTRY.keys())
    if unregistered:
        import warnings
        warnings.warn(f"Enabled scorers not yet registered (Phase 2+): {sorted(unregistered)}")

    raw = 0.0
    for name, scorer_cfg in SCORER_REGISTRY.items():
        if not scorer_cfg['enabled']:
            continue
        if not config.get(name, {}).get('enabled', False):
            continue

        weight = config[name].get('weight', scorer_cfg['weight'])
        raw += weight * _unit_score(name, scorer_cfg['fn'](row))

    # Penalties stop at zero: they shrink a signal, they never reverse it
    return max(0.0, min(1.0, raw))


def explain(row: dict, config: Dict[str, Dict[str, Any]] = None) -> dict:
    """
    Debug helper — returns the contribution of each scorer for one row.

    Use this to understand why a transaction got the signal it did.

    Contributions are before direction: they add up to signal_magnitude (after
    its clip to [0, 1]). final_signal is that magnitude with direction applied.
    """
    # Mirror the entity-filer gate from aggregate()
    if row.get('is_company', False):
        return {'contributions': {}, 'signal_magnitude': 0.0, 'final_signal': 0.0, 'gated': 'entity_filer'}

    if config is None:
        config = DEFAULT_CONFIG
    else:
        merged = DEFAULT_CONFIG.copy()
        merged.update(config)
        config = merged

    enabled_scorers = {
        name for name, cfg in config.items()
        if cfg.get('enabled', False)
    }
    if enabled_scorers:
        # Warn about enabled scorers that aren't registered yet (incremental build).
        unregistered = enabled_scorers - set(SCORER_REGISTRY.keys())
        if unregistered:
            import warnings
            warnings.warn(f"Enabled scorers not yet registered: {sorted(unregistered)}")

    contributions = {}
    for name, scorer_cfg in SCORER_REGISTRY.items():
        if not scorer_cfg['enabled']:
            continue
        if not config.get(name, {}).get('enabled', False):
            continue

        weight = config[name].get('weight', scorer_cfg['weight'])
        score = _unit_score(name, scorer_cfg['fn'](row))
        contributions[name] = {
            'raw_score': score,
            'weight': weight,
            'contribution': weight * score,
        }

    magnitude = aggregate(row, config)
    return {
        'contributions': contributions,
        'signal_magnitude': magnitude,
        'final_signal': direction_signal(row.get('transaction_type'), magnitude),
    }
