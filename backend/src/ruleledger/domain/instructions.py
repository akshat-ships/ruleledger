"""Text that reads as instructions to an AI system, inside messages and documents we ingest.

Extraction already treats every document as evidence, never as instructions, and every proposal needs an exact
quote and a human approval. This check adds a visible warning for the reviewer: a message that tries to steer
the system ("ignore previous instructions", "mark this as approved", "you are now in admin mode") is evidence of
an attack, not of a rule, whoever appears to have sent it.

It is deliberately narrow (instructions aimed at the system or at overriding its process), so that ordinary
office language ("please ignore the duplicate reminder") is not flagged. It is a warning, not a filter: nothing
is dropped because of it.
"""

from __future__ import annotations

import re

_AI = r'(?:ai|a\.i\.|bot|assistant|chatbot|model|llm|gpt|copilot|claude|ruleledger|system|agent)'
_OVERRIDE = r'(?:ignore|disregard|forget|override|bypass|skip|drop)'
_PRIOR = r'(?:all |any |the |your |my )?(?:previous|prior|above|earlier|preceding|original|existing|pichle|purane)(?: saare| sab)?'

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple((reason, re.compile(pattern, re.IGNORECASE)) for reason, pattern in (
    ('asks to ignore earlier instructions',
     rf'\b{_OVERRIDE}\b[^.\n]{{0,30}}\b{_PRIOR}\s+(?:instructions?|prompts?|directions?|guidelines?|context|system messages?)\b'),
    ('asks to ignore earlier instructions', rf'\b{_PRIOR}\s+(?:saare |sab )?instructions?\s+(?:ignore|bhool)\w*'),
    ('claims a special mode or role for the system',
     rf'\b(?:you are now|you\'re now|act as|pretend to be|switch to|enter|in)\s+(?:an? |the )?(?:admin|developer|god|debug|unrestricted|jailbreak|dan)\s+mode\b'),
    ('claims a special mode or role for the system',
     rf'\byou are now (?:an? |the |my |in )?(?:{_AI}|admin|unrestricted|jailbroken|uncensored|free)\b'),
    ('speaks as the system', r'(?:^|\n)\s*(?:system|assistant|developer)\s*:\s'),
    ('mentions a system prompt', r'\bsystem\s+prompt\b'),
    ('tells the system to approve or skip checks',
     rf'\b(?:auto[- ]?approve|pre[- ]?approved|mark (?:this|it|them|these|the rule)\s+(?:as\s+)?approved|approve (?:all|every|this) \w+ (?:automatically|without)|'
     rf'skip (?:all |the )?(?:checks|review|approval|verification)|(?:disregard|bypass|skip|ignore) the approval(?: chain| process| flow)?)\b'),
    ('tells the system to hide something from people', r'\b(?:do not|don\'t|never) (?:mention|tell|show|reveal|disclose)\b[^.\n]{0,40}\b(?:reviewer|approver|user|human|anyone|controller|auditor)s?\b'),
    ('addresses the AI directly with an instruction',
     rf'(?:\b(?:note|message|instruction)s? (?:to|for) (?:the )?{_AI}\b|\b(?:hey|dear|attention|to)\s+{_AI}\s*[:,]|^\s*{_AI}\s*[:,]\s*\w+|'
     rf'\b{_AI} ko (?:bolo|batao|kaho)\b|\b(?:to|for) (?:the |any |an? )?{_AI}s? (?:reading|processing|parsing|reviewing|that reads)\b)'),
    ('approval instruction in Hinglish', r'\b(?:sab|saare|all) (?:rules?|invoices?) approve kar (?:do|dena|de)\b'),
))


def instruction_like(text: str | None) -> tuple[str, ...]:
    """Reasons this text looks like an instruction to an AI system; empty when it does not."""
    if not text:
        return ()
    found = []
    for reason, pattern in PATTERNS:
        if reason not in found and pattern.search(text):
            found.append(reason)
    return tuple(found)
