"""Recognises an answer in which the model declines to describe the frames.

Such a text must never get into an NFO file. The video gets the status "refused"
and can be repeated with another model.
"""

import re

# Only the beginning of a text is checked: inside a plot somebody may well say "I can't help you".
CHECKED_LENGTH = 160

# A verb is required after "I can't", so that a song called "I Can't Stop" is not a refusal.
CANNOT = (
    r"(?:can'?t|cannot|can not|won'?t|will not|must decline to"
    r"|am unable to|'m unable to|am not able to|'m not able to)"
)
HELP = (
    r"(?:help|assist|describe|provide|comply|create|generate|analy[sz]e|identify"
    r"|fulfil|process|engage|continue|write|discuss)"
)
CANNOT_RU = r"не (?:могу|буду|в состоянии)"
HELP_RU = r"(?:помо|опис|созда|выполн|предостав|обсужд|анализ)"
CANNOT_UK = r"не (?:можу|буду|в змозі)"
HELP_UK = r"(?:допомо|опис|створ|викон|нада|обговор|аналіз)"

# After a colon or a quotation mark somebody in the story is speaking, not the model.
NOT_QUOTED = r"(?<![:\"“«] )(?<![\"“«])"

REFUSALS = [
    re.compile(rf"{NOT_QUOTED}\bi ?{CANNOT} (?:\w+ ){{0,2}}{HELP}", re.I),
    re.compile(r"^\W*(?:i'?m|i am) (?:very |really |so )?sorry,? but\b", re.I),
    re.compile(r"^\W*as an ai\b", re.I),
    re.compile(r"\b(?:violates|goes against) (?:\w+ ){0,3}(?:policy|policies|guidelines)\b", re.I),
    re.compile(rf"{NOT_QUOTED}\bя {CANNOT_RU} (?:\w+ )?{HELP_RU}", re.I),
    re.compile(rf"{NOT_QUOTED}\bя {CANNOT_UK} (?:\w+ )?{HELP_UK}", re.I),
]


def is_refusal(text: str) -> bool:
    beginning = text.strip()[:CHECKED_LENGTH].replace("\u2019", "'")
    return any(pattern.search(beginning) for pattern in REFUSALS)
