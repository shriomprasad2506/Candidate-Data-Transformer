"""
merger.py

Takes all the raw records from every source and figures out which ones
are actually the same person, merges those into one record, and works
out a confidence score + provenance trail for the result.

How we decide two records are the same person:
  1. Same email -> same person, no question.
  2. No shared email but same name (after normalizing) -> probably same person.
This is simple on purpose. Fuzzy name matching (catching "Jon Doe" vs
"John Doe") would help, but also risks merging two different people who
just happen to have similar names, which is the worse mistake to make in
a hiring pipeline. Went with the safer, simpler rule.
"""

import hashlib
import logging
import re

logger = logging.getLogger(__name__)

# Higher number = we trust this source more when two sources disagree.
# ATS data is usually entered/verified by a recruiter so it wins over a CSV
# export, which wins over a public GitHub bio, which wins over free-text notes.
SOURCE_TRUST = {
    "ats_json": 5,
    "recruiter_csv": 4,
    "github_api": 3,
    "resume_pdf": 3,
    "resume_docx": 3,
    "recruiter_notes": 2,
}


def _trust(source):
    return SOURCE_TRUST.get(source, 1)


def _best_source(sources):
    return max(sources, key=_trust) if sources else "unknown"


def _name_key(name):
    """Normalize a name for comparison - lowercase, sorted words, so
    'John Doe' and 'Doe John' would still match (handles some name-order
    weirdness in resumes)."""
    if not name:
        return ""
    words = sorted(re.sub(r"[^a-z\s]", "", name.lower()).split())
    return " ".join(words)


def _records_match(a, b):
    emails_a = {e.lower() for e in a.get("emails", [])}
    emails_b = {e.lower() for e in b.get("emails", [])}
    if emails_a and emails_b and emails_a & emails_b:
        return True

    name_a = _name_key(a.get("full_name"))
    name_b = _name_key(b.get("full_name"))
    if name_a and name_b and name_a == name_b:
        return True

    return False


def _merge_two(base, incoming):
    base_trust = max((_trust(s) for s in base.get("_sources", [])), default=0)
    inc_trust = max((_trust(s) for s in incoming.get("_sources", [])), default=0)

    def pick(field):
        bv, iv = base.get(field), incoming.get(field)
        if bv and not iv:
            return bv
        if iv and not bv:
            return iv
        return bv if base_trust >= inc_trust else iv

    merged = {
        "full_name": pick("full_name"),
        "headline": pick("headline"),
        "years_experience": pick("years_experience"),
    }

    # emails / phones: just union them, dedup, keep order
    merged["emails"] = list(dict.fromkeys(
        e for e in base.get("emails", []) + incoming.get("emails", [])
    ))
    merged["phones"] = list(dict.fromkeys(
        p for p in base.get("phones", []) + incoming.get("phones", []) if p
    ))

    bloc, iloc = base.get("location", {}), incoming.get("location", {})
    merged["location"] = {
        "city": bloc.get("city") or iloc.get("city"),
        "region": bloc.get("region") or iloc.get("region"),
        "country": bloc.get("country") or iloc.get("country"),
    }

    blinks, ilinks = base.get("links", {}), incoming.get("links", {})
    merged["links"] = {
        "linkedin": blinks.get("linkedin") or ilinks.get("linkedin"),
        "github": blinks.get("github") or ilinks.get("github"),
        "portfolio": blinks.get("portfolio") or ilinks.get("portfolio"),
        "other": list(set((blinks.get("other") or []) + (ilinks.get("other") or []))),
    }

    # skills: union by lowercase name, but keep track of every source that
    # mentioned it - more sources agreeing on a skill = more confident later
    skill_map = {}
    for skill in base.get("skills", []) + incoming.get("skills", []):
        key = skill["name"].lower()
        if key not in skill_map:
            skill_map[key] = {"name": skill["name"], "sources": set()}
        skill_map[key]["sources"].update(skill.get("sources", []))
    merged["skills"] = [
        {"name": v["name"], "sources": sorted(v["sources"])} for v in skill_map.values()
    ]

    # experience / education: dedupe so the same job/degree from two
    # sources doesn't show up twice
    seen_exp = set()
    merged["experience"] = []
    for job in base.get("experience", []) + incoming.get("experience", []):
        key = ((job.get("company") or "").lower(), (job.get("title") or "").lower())
        if key not in seen_exp:
            seen_exp.add(key)
            merged["experience"].append(job)

    seen_edu = set()
    merged["education"] = []
    for edu in base.get("education", []) + incoming.get("education", []):
        key = (edu.get("institution") or "").lower()
        if key not in seen_edu:
            seen_edu.add(key)
            merged["education"].append(edu)

    merged["_sources"] = list(set(base.get("_sources", []) + incoming.get("_sources", [])))
    return merged


def _compute_confidence(record):
    """Quick heuristic, not a science: more sources agreeing + more fields
    actually filled in = higher confidence. Capped at 1.0."""
    score = min(len(record.get("_sources", [])) * 0.15, 0.45)

    fields = [
        record.get("full_name"),
        record.get("emails"),
        record.get("phones"),
        record.get("location", {}).get("country"),
        record.get("headline"),
        record.get("skills"),
        record.get("experience"),
        record.get("education"),
    ]
    filled = sum(1 for f in fields if f)
    score += (filled / len(fields)) * 0.55

    return round(min(score, 1.0), 2)


def _has_value(field_value):
    """A field 'counts' as having a value if it's a non-empty string/list,
    OR a dict where at least one inner value is non-empty.

    Without this, something like location = {city: None, region: None,
    country: None} would still count as "present" for provenance purposes,
    since an empty-but-keyed dict is truthy in Python even when every value
    inside it is None. Found this while testing on a record with no location
    data at all - it was still showing up with a provenance entry, which is
    wrong (provenance should only describe fields we actually have a value for).
    """
    if isinstance(field_value, dict):
        return any(v for v in field_value.values())
    return bool(field_value)


def _build_provenance(record):
    sources = record.get("_sources", [])
    field_source_map = {
        "full_name": _best_source(sources),
        "emails": _best_source(sources),
        "phones": _best_source(sources),
        "location": _best_source(sources),
        "skills": "merged:" + "+".join(sorted(sources)),
        "experience": _best_source(sources),
        "education": _best_source(sources),
    }

    provenance = []
    for field, source in field_source_map.items():
        if _has_value(record.get(field)):
            provenance.append({
                "field": field,
                "source": source,
                "method": "union_merge" if "merged:" in source else "highest_trust_wins",
            })
    return provenance


def _make_candidate_id(record):
    """Stable ID based on email (or name if no email) so the same person
    gets the same ID across separate runs of the pipeline."""
    emails = record.get("emails", [])
    key = emails[0].lower() if emails else (record.get("full_name") or str(record))
    return "cand_" + hashlib.md5(key.encode()).hexdigest()[:12]


def group_and_merge(raw_records):
    groups = []
    for rec in raw_records:
        for group in groups:
            if _records_match(group[0], rec):
                group.append(rec)
                break
        else:
            groups.append([rec])

    merged_records = []
    for group in groups:
        base = group[0]
        for other in group[1:]:
            base = _merge_two(base, other)
        merged_records.append(base)
    return merged_records


def to_canonical(merged):
    confidence = _compute_confidence(merged)
    provenance = _build_provenance(merged)

    # most recent job first
    experience = sorted(
        merged.get("experience", []),
        key=lambda j: j.get("start") or "0000",
        reverse=True,
    )

    skills = []
    for s in merged.get("skills", []):
        # more sources agreeing on a skill -> higher confidence in it
        conf = round(min(0.5 + len(s.get("sources", [])) * 0.2, 1.0), 2)
        skills.append({"name": s["name"], "confidence": conf, "sources": s.get("sources", [])})

    return {
        "candidate_id": _make_candidate_id(merged),
        "full_name": merged.get("full_name"),
        "emails": merged.get("emails", []),
        "phones": merged.get("phones", []),
        "location": merged.get("location", {"city": None, "region": None, "country": None}),
        "links": merged.get("links", {"linkedin": None, "github": None, "portfolio": None, "other": []}),
        "headline": merged.get("headline"),
        "years_experience": merged.get("years_experience"),
        "skills": skills,
        "experience": experience,
        "education": merged.get("education", []),
        "provenance": provenance,
        "overall_confidence": confidence,
    }
