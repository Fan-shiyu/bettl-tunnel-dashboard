"""Sentence-aware trimming for declines (B1) and the five capped explanation parts (B2)."""
from __future__ import annotations

import re

PARTS = ("what_you_see", "how_to_read", "what_stands_out", "what_it_means", "caveat")
LABELS = {"what_you_see": "What you see", "how_to_read": "How to read it", "what_stands_out": "What stands out",
          "what_it_means": "What it means", "caveat": "Caveat"}
MAX_PART_WORDS = 35
# A sentence ends at . ! or ? followed by whitespace, unless the dot belongs to a number (96.1) or a short abbreviation.
_SPLIT = re.compile(r"(?<!\b[A-Z]\.)(?<!e\.g\.)(?<!i\.e\.)(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def sentences(text):
    text = " ".join(str(text or "").split())
    return [s.strip() for s in _SPLIT.split(text) if s.strip()] if text else []


def first_sentences(text, n=2):
    """(trimmed text, trimmed?) keeping the first n sentences."""
    parts = sentences(text)
    if len(parts) <= n:
        return " ".join(parts), False
    return " ".join(parts[:n]), True


def words(text):
    return len(str(text or "").split())


def cap_words(text, limit=MAX_PART_WORDS):
    """(text, trimmed?): whole sentences while within the limit; a first sentence longer than the limit is cut at a word."""
    parts = sentences(text)
    kept, count = [], 0
    for part in parts:
        n = words(part)
        if count + n > limit:
            break
        kept.append(part)
        count += n
    if kept:
        out = " ".join(kept)
        return out, out != " ".join(parts)
    if not parts:
        return "", False
    cut = " ".join(parts[0].split()[:limit]).rstrip(",;:")
    return (cut if cut.endswith((".", "!", "?")) else cut + "."), True


def normalise_explanation(value):
    """A dict with the five parts (strings), from a dict or a legacy free-text explanation."""
    if isinstance(value, dict):
        return {k: " ".join(str(value.get(k) or "").split()) for k in PARTS}
    text = str(value or "").strip()
    if not text:
        return {k: "" for k in PARTS}
    # Legacy text: numbered parts 1. to 5. become the five fields.
    pieces = [p.strip() for p in re.split(r"(?m)^\s*[1-5][.)]\s*", text) if p.strip()]
    if len(pieces) == 5:
        return dict(zip(PARTS, pieces))
    return {"what_you_see": text, "how_to_read": "", "what_stands_out": "", "what_it_means": "", "caveat": ""}


def explanation_text(value):
    """Labelled plain text of an explanation (dict or string), for grounding checks, logs and the judge."""
    if isinstance(value, dict):
        return "\n".join(f"{LABELS[k]}: {value[k]}" for k in PARTS if value.get(k))
    return str(value or "")


def has_explanation(value):
    return any(str(v).strip() for v in value.values()) if isinstance(value, dict) else bool(str(value or "").strip())
