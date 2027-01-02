"""Where a model call is processed, read from the model ID the call was metered under (ADR-127, ADR-116).

Both providers' policies only accept IDs whose location is fixed: Foundry takes only US Data Zone deployments named
after their model, and Bedrock takes geographic inference profiles or single-region models. So the ID recorded with
each metered call is enough to say where it ran. An ID that matches neither is shown as unknown, never guessed.
"""

import re

from ruleledger.ai.foundry_runtime import MODELS as FOUNDRY_MODELS

_PROFILE = re.compile(r'(us|eu|apac|jp|in)\.[a-z0-9-]+\.[a-z0-9][a-z0-9.:-]*')
_SINGLE_REGION = re.compile(r'(amazon|anthropic|cohere|meta|mistral)\.[a-z0-9][a-z0-9.-]*(:[0-9]+)?')
_GEOGRAPHY = {'us': 'United States', 'eu': 'Europe', 'apac': 'Asia Pacific', 'jp': 'Japan', 'in': 'India'}


def where(model_id: str) -> dict:
    """{'provider', 'location'} for a metered model ID; both None when it can't be told."""
    if model_id in FOUNDRY_MODELS:
        return {'provider': 'Microsoft Foundry', 'location': 'United States (US Data Zone)'}
    profile = _PROFILE.fullmatch(model_id or '')
    if profile:
        return {'provider': 'Amazon Bedrock', 'location': _GEOGRAPHY[profile.group(1)]}
    if _SINGLE_REGION.fullmatch(model_id or ''):
        return {'provider': 'Amazon Bedrock', 'location': "The deployment's AWS region"}
    return {'provider': None, 'location': None}
