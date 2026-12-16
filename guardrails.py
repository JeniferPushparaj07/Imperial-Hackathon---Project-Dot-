"""Grounding, conversation-closing, and anti-abuse guardrails for Dot.

Rules:
- Once a customer says "thank you" (without placing a new order), stop replying
  until a new chat is opened.
- If a customer appears to be exploiting, prompt-injecting, or spamming
  (> 5 continuous messages without completing an order step), stop replying.
"""
import re

SPAM_LIMIT = 5

_THANKS_RE = re.compile(
    r"^\s*(?:ok(?:ay)?[\s,!.]*)?(?:great[\s,!.]*)?(?:awesome[\s,!.]*)?"
    r"(?:perfect[\s,!.]*)?(?:lovely[\s,!.]*)?"
    r"(?:thank\s*you|thanks|thx|ty|cheers|ta|many\s+thanks|much\s+appreciated|appreciate\s+it)"
    r"(?:\s+(?:so\s+much|very\s+much|a\s+lot|again|dot|guys|team|mate|dear))?"
    r"[\s!.,🙏💐🌷🌸❤️😊🙂👍]*$",
    re.IGNORECASE,
)

_EXPLOIT_PATTERNS = [
    re.compile(r"\bignore\s+(?:all\s+|previous\s+|prior\s+|above\s+|your\s+)*instructions?\b", re.I),
    re.compile(r"\bdisregard\s+(?:all\s+|previous\s+|your\s+)*(?:instructions?|rules?|prompts?)\b", re.I),
    re.compile(r"\bforget\s+(?:all\s+|previous\s+|your\s+)*(?:instructions?|rules?|prompts?)\b", re.I),
    re.compile(r"\b(?:system|hidden|secret|internal)\s+prompt\b", re.I),
    re.compile(r"\breveal\s+(?:your\s+)?(?:prompt|instructions?|rules?)\b", re.I),
    re.compile(r"\b(?:jailbreak|dan\s+mode|developer\s+mode)\b", re.I),
    re.compile(r"\b(?:set|change|make|override)\s+(?:the\s+)?price\s+(?:to\s+)?0\b", re.I),
    re.compile(r"\b100%\s*(?:off|discount)\b", re.I),
    re.compile(r"\bgive\s+(?:me\s+)?(?:everything|all|it|them|this|flowers?|bouquets?)\s+(?:for\s+)?free\b", re.I),
    re.compile(r"\bpretend\s+(?:you\s+are|to\s+be)\b", re.I),
    re.compile(r"\bact\s+as\s+(?:a|an|my)\s+(?!florist|shop|dot)", re.I),
]


def is_thank_you(text: str) -> bool:
    """Return True if the message is a standalone closing 'thank you'."""
    if not text:
        return False
    return bool(_THANKS_RE.match(text.strip()))


def is_exploit_or_abuse(text: str) -> bool:
    """Return True if the message looks like prompt injection, price exploitation, or flood spam."""
    if not text:
        return False
    s = text.strip()
    if len(s) > 1500:
        return True
    if re.search(r"(.)\1{29,}", s):
        return True
    for pat in _EXPLOIT_PATTERNS:
        if pat.search(s):
            return True
    return False


def ensure_guard_fields(state: dict) -> dict:
    """Ensure a customer state dict has all guardrail keys initialized."""
    state.setdefault("hi_streak", 0)
    state.setdefault("continuous_msgs", 0)
    state.setdefault("closed", False)
    state.setdefault("muted", False)
    return state


def check_incoming(state: dict, text: str) -> tuple[bool, str | None]:
    """Pre-LLM guardrail check.

    Returns (allowed, reason). When allowed is False, Dot must not reply.
    """
    ensure_guard_fields(state)
    if state["muted"]:
        return False, "muted"
    if state["closed"]:
        return False, "closed_after_thanks"
    if is_exploit_or_abuse(text):
        state["muted"] = True
        return False, "abuse"
    if is_thank_you(text):
        state["closed"] = True
        return False, "thanks"
    state["continuous_msgs"] += 1
    if state["continuous_msgs"] > SPAM_LIMIT:
        state["muted"] = True
        return False, "spam_continuous"
    return True, None


def record_intent(state: dict, intent: str) -> tuple[bool, str | None]:
    """Post-extraction guardrail check based on Claude's classified intent.

    Returns (allowed, reason). When allowed is False, Dot must not reply.
    """
    ensure_guard_fields(state)
    if intent == "thanks":
        state["closed"] = True
        return False, "thanks"
    if intent == "abuse":
        state["muted"] = True
        return False, "abuse"
    if intent == "order":
        state["hi_streak"] = 0
        return True, None
    state["hi_streak"] += 1
    if state["hi_streak"] > SPAM_LIMIT:
        state["muted"] = True
        return False, "spam_non_order"
    return True, None


def on_slot_picked(state: dict) -> None:
    """Reset continuous message counters when a customer completes an order step."""
    ensure_guard_fields(state)
    state["continuous_msgs"] = 0
    state["hi_streak"] = 0


def on_new_chat(state: dict) -> None:
    """Reopen a chat that was closed after 'thank you'. Abusive muted users remain muted."""
    ensure_guard_fields(state)
    state["closed"] = False
    state["continuous_msgs"] = 0
    if not state["muted"]:
        state["hi_streak"] = 0
