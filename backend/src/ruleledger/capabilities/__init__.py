"""Optional, per-workspace deterministic capabilities. Disabled unless an owner enables them."""

from importlib import import_module

REGISTRY = {'ap': 'ruleledger.capabilities.ap'}


def load(name: str):
    if name not in REGISTRY:
        raise KeyError('Unknown capability')
    return import_module(REGISTRY[name])
