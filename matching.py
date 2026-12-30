"""Normalize legal-entity attributes and score candidates independently of search rank."""
from difflib import SequenceMatcher
import re
import unicodedata
from urllib.parse import urlsplit

SUFFIXES = {
    "co", "company", "corp", "corporation", "inc", "ltd", "limited", "llc",
    "gmbh", "pte", "plc", "kk", "주", "주식회사", "유한회사", "株式会社",
}


def normalize_text(value):
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return " ".join(re.sub(r"[^\w]+", " ", value, flags=re.UNICODE).split())


def normalize_name(value):
    words = normalize_text(value).split()
    while words and words[0] in {"주", "주식회사", "유한회사", "株式会社"}:
        words.pop(0)
    while words and words[-1] in SUFFIXES:
        words.pop()
    return " ".join(words)


def normalize_domain(value):
    value = (value or "").strip()
    if not value:
        return ""
    try:
        host = urlsplit(value if "://" in value else "//" + value).hostname or ""
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return ""
    return host.removeprefix("www.") if "." in host else ""


def normalize(record):
    country = (record.get("country") or "").strip().upper()
    reg = "".join(c for c in normalize_text(record.get("registration")) if c.isalnum())
    names = sorted({
        name for item in [record["name"], *record.get("aliases", [])]
        if (name := normalize_name(item))
    })
    return {
        "names": names,
        "compact_names": sorted({name.replace(" ", "") for name in names}),
        "domain": normalize_domain(record.get("domain")),
        "country": country,
        "city": normalize_text(record.get("city")),
        "address": normalize_text(record.get("address")),
        "registration_key": f"{country}:{reg}" if country and reg else "",
    }


def name_similarity(a, b):
    return max(
        (SequenceMatcher(None, left, right, autojunk=False).ratio()
         for left in a["compact_names"] for right in b["compact_names"]),
        default=0.0,
    )


def compare(incoming, canonical):
    def same(field):
        return bool(incoming[field]) and incoming[field] == canonical[field]

    country_conflict = bool(incoming["country"] and canonical["country"]) and not same("country")
    registry_conflict = (
        bool(incoming["registration_key"] and canonical["registration_key"])
        and same("country") and not same("registration_key")
    )
    name = name_similarity(incoming, canonical)
    domain = same("domain")
    city = same("city") and same("country")
    address = same("address") and city
    exact_registry = same("registration_key")
    blocked = country_conflict or registry_conflict
    corroborated = exact_registry or (name >= 0.85 and (domain or address))

    score = 1.0 if exact_registry else min(
        1.0, 0.55 * name + 0.30 * domain + 0.20 * address + 0.05 * city
    )
    return {
        "score": round(score, 4),
        "blocked": blocked,
        "corroborated": corroborated,
        "evidence": {
            "name_similarity": round(name, 4),
            "domain_equal": domain,
            "city_equal": city,
            "address_equal": address,
            "registration_equal": exact_registry,
            "country_conflict": country_conflict,
            "registration_conflict": registry_conflict,
        },
    }


def decide(candidates, threshold=0.75, margin=0.12):
    """Return an auditable match, review or no-match; never link a blocked candidate."""
    ranked = sorted(candidates, key=lambda row: (-row["score"], row["entity_id"]))
    eligible = [row for row in ranked if not row["blocked"]]
    if not eligible or eligible[0]["score"] < 0.45:
        return {"status": "no_match", "entity_id": None, "reason": "no_eligible_candidate"}
    exact = [row for row in eligible if row["evidence"]["registration_equal"]]
    if len(exact) == 1:
        return {"status": "matched", "entity_id": exact[0]["entity_id"], "reason": "registry"}
    if len(exact) > 1:
        return {"status": "review", "entity_id": None, "reason": "registry_collision"}
    best = eligible[0]
    gap = round(best["score"] - eligible[1]["score"], 4) if len(eligible) > 1 else 1.0
    if not best["corroborated"]:
        return {"status": "review", "entity_id": None, "reason": "insufficient_evidence"}
    if best["score"] < threshold:
        return {"status": "review", "entity_id": None, "reason": "below_threshold"}
    if gap < margin:
        return {"status": "review", "entity_id": None, "reason": "ambiguous_candidates"}
    return {"status": "matched", "entity_id": best["entity_id"], "reason": "corroborated_match"}


def baseline(incoming, catalog):
    """Unique normalized-name equality, used as the simple reference policy."""
    hits = [
        entity_id for entity_id, canonical in catalog.items()
        if set(incoming["names"]) & set(canonical["names"])
    ]
    return {
        "status": "matched" if len(hits) == 1 else ("review" if hits else "no_match"),
        "entity_id": hits[0] if len(hits) == 1 else None,
    }
