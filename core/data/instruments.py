"""Identity rules shared by market-data callers."""

import re

XAUUSD = "XAUUSD"
GOLD_FUTURES = "GC=F"

_SPOT = r"xau(?:\s*[/\-]?\s*usd)?"
_FUTURES = r"(?:gc=f|(?:comex\s+)?gold\s+futures?)"
_SPOT_EXACT = re.compile(rf"(?:{_SPOT}|(?:spot\s+)?gold(?:\s+(?:spot|cfd))?)", re.I)


def gold_symbol(symbol: str) -> str | None:
    value = symbol.strip()
    if re.fullmatch(_FUTURES, value, re.I):
        return GOLD_FUTURES
    if _SPOT_EXACT.fullmatch(value):
        return XAUUSD
    return None


def gold_in_message(message: str) -> str | None:
    # Explicit XAU intent wins even when the message warns against using futures.
    if re.search(rf"(?<![\w]){_SPOT}(?![\w]|\s*[/\-]\s*[a-z])", message, re.I):
        return XAUUSD
    if re.search(r"\b(?:spot gold|gold (?:spot|cfd))\b", message, re.I):
        return XAUUSD
    for match in re.finditer(rf"(?<![\w]){_FUTURES}(?![\w])", message, re.I):
        if not re.search(r"\b(?:not|instead of|rather than|without)\s+$", message[:match.start()], re.I):
            return GOLD_FUTURES
    if re.search(r"\bgold\b", message, re.I):
        return XAUUSD
    return None


def gold_fetch_intent(message: str) -> str | None:
    if re.match(r"^\s*(?:fetch|load|get|download|pull|show me)\b", message, re.I):
        return gold_in_message(message)
    return None
