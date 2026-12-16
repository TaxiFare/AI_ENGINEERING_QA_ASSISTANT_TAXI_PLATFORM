"""Detect criteria that name a quality without a measurable target.
This is a deliberately small phrase list, not a judgement of clarity: a criterion
that is not flagged here is not thereby proven to be clear.
"""

import re

RULES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.I), question)
    for pattern, question in (
        (
            r"\b(fast enough|quickly|responsive)\b",
            "What response time is required (a number and a percentile), for which "
            "endpoint and under which load?",
        ),
        (
            r"\b(significant(ly)?|a lot)\b",
            "How is the change measured, and which threshold triggers the action?",
        ),
        (
            r"\b(more accurate|better|improved?)\b",
            "Which metric defines this, on which data, and what minimum difference counts?",
        ),
        (
            r"\b(enough|appropriate(ly)?|reasonabl[ey])\b",
            "Which measurable condition satisfies this criterion?",
        ),
    )
)


def clarification_question(criterion: str) -> str | None:
    if any(character.isdigit() for character in criterion):
        return None
    for pattern, question in RULES:
        match = pattern.search(criterion)
        if match:
            return f'"{match[0]}" has no measurable target. {question}'
    return None
