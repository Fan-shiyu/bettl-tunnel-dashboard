"""Agent catalogue access: entries, a small BM25 keyword search with synonyms, components and the glossary.

No external service: BM25 is computed in memory over the catalogue fields; component matching uses difflib.
"""
from __future__ import annotations

from collections import Counter
import difflib
from functools import lru_cache
import json
import math
import re
from pathlib import Path

import yaml

from .config import ROOT

CATALOG_FILE = ROOT / "prod_output" / "round9" / "agent_catalog.json"
SYNONYM_FILE = Path(__file__).with_name("synonyms.yaml")
STOP = {"the", "a", "an", "of", "in", "on", "and", "or", "to", "is", "are", "was", "were", "what", "which", "how", "did", "do",
        "does", "for", "this", "that", "it", "its", "with", "by", "be", "there", "de", "het", "een", "van", "en", "is", "er", "wat",
        "welke", "hoe", "die", "dat", "voor", "met", "op", "in", "te", "zijn", "was", "waren", "me", "about", "show", "tell"}


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9][a-z0-9\-]*", str(text).lower()) if t not in STOP]


@lru_cache(maxsize=1)
def catalog():
    if not CATALOG_FILE.exists():
        from prod_app import build_catalog
        build_catalog.build()
    return json.loads(CATALOG_FILE.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def entries():
    """Catalogue entries keyed by id (element id, or function id for function entries)."""
    out = {}
    for entry in catalog()["entries"]:
        out[entry.get("element_id") or entry["function_id"]] = entry
    return out


def function_entry(function_id):
    entry = entries().get(function_id)
    return entry if entry and not entry.get("element_id") else None


def pages():
    return {p["page_id"]: p for p in catalog()["pages"]}


@lru_cache(maxsize=1)
def synonyms():
    data = yaml.safe_load(SYNONYM_FILE.read_text(encoding="utf-8"))
    terms = {k.lower(): v for k, v in data["terms"].items()}
    try:
        from bettl_analytics.db import query
        for row in query("SELECT raw_value, label_en FROM dim_label WHERE label_type = 'system_code'"):
            terms.setdefault(row["raw_value"].lower(), {"expand": tokens(row["label_en"]), "system": row["raw_value"]})
    except Exception:  # noqa: BLE001 - the glossary is optional for the synonym list
        pass
    return {"terms": terms, "definitions": {k.lower(): v for k, v in data["definitions"].items()}}


def expand(text):
    """The text plus the synonym expansions of every term it contains (multi-word terms first)."""
    lowered = f" {str(text).lower()} "
    extra, hits = [], []
    for term, spec in sorted(synonyms()["terms"].items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", lowered):
            extra += spec.get("expand", [])
            hits.append(term)
    return (str(text) + " " + " ".join(extra)).strip(), hits


# ---------------------------------------------------------------------------------------------------------------- BM25
def _doc_text(entry):
    parts = [entry.get("function_id", ""), entry.get("function_id", "").replace("_", " "), entry.get("concept", ""), entry.get("topic", ""),
             entry.get("production_page") or "", entry.get("explain_what", ""), " ".join(entry.get("explain_how_to_read") or []),
             entry.get("explain_watch_for", ""), " ".join(entry.get("example_questions") or [])]
    try:
        from bettl_analytics.registry import REGISTRY
        spec = REGISTRY.get(entry["function_id"])
        if spec:
            parts += [spec.question, spec.when_to_use]
    except Exception:  # noqa: BLE001
        pass
    # Concept and example questions weigh double: they are what users ask.
    parts += [entry.get("concept", "")] + list(entry.get("example_questions") or [])
    return " ".join(parts)


@lru_cache(maxsize=1)
def _index():
    docs = {key: Counter(tokens(_doc_text(e))) for key, e in entries().items()}
    lengths = {k: sum(c.values()) for k, c in docs.items()}
    avg = sum(lengths.values()) / max(len(lengths), 1)
    df = Counter()
    for counter in docs.values():
        df.update(counter.keys())
    return docs, lengths, avg, df


def bm25(query_text, k1=1.4, b=0.75):
    docs, lengths, avg, df = _index()
    n = len(docs)
    scores = {}
    for key, counter in docs.items():
        score = 0.0
        for term in set(tokens(query_text)):
            if term not in counter:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            tf = counter[term]
            score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * lengths[key] / avg))
        if score > 0:
            scores[key] = score
    return sorted(scores.items(), key=lambda kv: -kv[1])


def search(query_text, page=None, kind=None, top=8):
    text, _ = expand(query_text)
    results = []
    for key, score in bm25(text):
        entry = entries()[key]
        if page and (entry.get("production_page") or "").lower() != str(page).lower() and not str(key).startswith(f"{page}-"):
            continue
        if kind and str(entry.get("kind", "")).lower() != str(kind).lower():
            continue
        results.append((key, entry, score))
        if len(results) >= top:
            break
    return results


# ---------------------------------------------------------------------------------------------------------------- components
@lru_cache(maxsize=1)
def components():
    """object_key -> {name, tag, system, system_label, object_class} for components with logbook activity."""
    from bettl_analytics.db import query
    labels = {r["raw_value"]: r["label_en"] for r in query("SELECT raw_value, label_en FROM dim_label WHERE label_type='system_code'")}
    classes = {r["raw_value"]: r["label_en"] for r in query("SELECT raw_value, label_en FROM dim_label WHERE label_type='object_class'")}
    rows = query("SELECT object_key, display_name_en, tag_code, system_code, object_class FROM dim_object WHERE logbook_rows_primary > 0")
    return {r["object_key"]: {"name": r["display_name_en"] or r["tag_code"], "tag": r["tag_code"], "system": r["system_code"],
                              "system_label": labels.get(r["system_code"], r["system_code"]),
                              "type": classes.get(r["object_class"], r["object_class"])} for r in rows}


ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
            "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "eerste": 1, "tweede": 2,
            "derde": 3, "vierde": 4}


def _normalise_component_text(text):
    t = str(text).lower()
    t = re.sub(r"\b(\d+)(st|nd|rd|th|e|de)\b", r"\1", t)
    for word, number in ORDINALS.items():
        t = re.sub(rf"\b{word}\b", str(number), t)
    t = t.replace("west tube", "tube 1").replace("east tube", "tube 2").replace("westbuis", "tube 1").replace("oostbuis", "tube 2")
    t = t.replace("buis 1", "tube 1").replace("buis 2", "tube 2")
    for term, spec in synonyms()["terms"].items():
        if spec.get("components") and re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", t):
            t += " " + " ".join(spec["components"])
    return t


def find_components(name, top=5):
    text = _normalise_component_text(name)
    words = set(tokens(text))
    numbers = set(re.findall(r"\b\d+\b", text))
    scored = []
    for key, comp in components().items():
        hay = f"{comp['name']} {comp['tag']} {comp['system_label']} {comp['type']}".lower()
        hay_words = set(tokens(hay))
        overlap = len(words & hay_words) / max(len(words), 1)
        name_numbers = set(re.findall(r"\b\d+\b", comp["name"].lower()))
        number_score = (1.0 if numbers and numbers <= name_numbers else 0.0) if numbers else 0.5
        ratio = difflib.SequenceMatcher(None, text, comp["name"].lower()).ratio()
        tag_hit = 1.0 if str(comp["tag"]).lower() in text else 0.0
        score = 0.45 * overlap + 0.3 * number_score + 0.25 * ratio + tag_hit
        scored.append((score, key, comp))
    scored.sort(key=lambda x: -x[0])
    return [{"object_key": k, "display_name": c["name"], "component_type": c["type"], "system": c["system_label"], "tag_code": c["tag"],
             "score": round(s, 3)} for s, k, c in scored[:top]]


# ---------------------------------------------------------------------------------------------------------------- glossary
@lru_cache(maxsize=1)
def _glossary_rows():
    from bettl_analytics.db import query
    return query("SELECT label_type, raw_value, label_en, explanation_en FROM dim_label "
                 "WHERE label_type IN ('system_code','object_class','family_group','quantity','unit','window_type')")


METHODS_TEXT = None


def methods_definitions():
    global METHODS_TEXT
    if METHODS_TEXT is None:
        try:
            text = (ROOT / "prod_app" / "views" / "p11_methods.py").read_text(encoding="utf-8")
            block = text.split('DEFINITIONS = """', 1)[1].split('"""', 1)[0]
            METHODS_TEXT = {m.group(1).lower(): m.group(2).strip() for m in re.finditer(r"- \*\*(.+?)\*\*: (.+)", block)}
        except Exception:  # noqa: BLE001
            METHODS_TEXT = {}
    return METHODS_TEXT


def define(term):
    raw = str(term).strip()
    text, hits = expand(raw)
    lowered = raw.lower()
    found = []
    syn = synonyms()
    keys = [lowered] + [syn["terms"][h].get("definition") for h in hits if syn["terms"][h].get("definition")]
    for key in keys:
        if key and key in syn["definitions"]:
            found.append({"term": key, "definition": syn["definitions"][key], "source": "glossary"})
    for key, value in methods_definitions().items():
        if lowered in key or key in lowered or any(k and k in key for k in keys[1:]):
            found.append({"term": key, "definition": value, "source": "Methods page"})
    for row in _glossary_rows():
        if lowered in (str(row["raw_value"]).lower(), str(row["label_en"]).lower()):
            found.append({"term": row["label_en"], "definition": row["explanation_en"] or row["label_en"], "source": f"dim_label ({row['label_type']})",
                          "code": row["raw_value"]})
    if not found:
        for key, entry, _ in search(text, top=2):
            found.append({"term": entry.get("concept"), "definition": entry.get("explain_what"), "source": f"catalogue ({key})"})
    seen, out = set(), []
    for item in found:
        if item["definition"] not in seen:
            seen.add(item["definition"])
            out.append(item)
    return out[:4]
