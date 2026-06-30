"""
tests.py - run with: python tests.py

Not using pytest/unittest here, just a simple check() helper - felt like
enough for the scope of this assignment without pulling in a test framework.
"""

import json
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))

from normalizers import (
    normalize_phone, normalize_date, canonicalize_skill,
    parse_skills, validate_email, normalize_name,
)
from merger import group_and_merge, to_canonical, _records_match, _has_value
from projector import project, validate_output

errors = []


def check(label, condition, got=None):
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}" + (f"  [got: {got!r}]" if got is not None else ""))
        errors.append(label)


# ───────────────────────── normalizers ─────────────────────────
print("\n-- normalizers --")

check("E164 Indian 10-digit", normalize_phone("9876543210") == "+919876543210")
check("E164 with +91 already", normalize_phone("+91 98765 43210") == "+919876543210")
check("E164 UK number still works", normalize_phone("+44 20 7946 0958") is not None)
check("invalid phone -> None", normalize_phone("abc") is None)
check("empty phone -> None", normalize_phone("") is None)

check("YYYY-MM passthrough", normalize_date("2024-07") == "2024-07")
check("YYYY-MM-DD -> YYYY-MM", normalize_date("2024-07-15") == "2024-07")
check("None date", normalize_date(None) is None)
check("'present' -> None", normalize_date("present") is None)
check("year only", normalize_date("2020") == "2020")

check("python -> Python", canonicalize_skill("python") == "Python")
check("js -> JavaScript", canonicalize_skill("js") == "JavaScript")
check("unknown skill gets title-cased, not dropped", canonicalize_skill("foobar") == "Foobar")

skills = parse_skills("Python, js, Docker")
check("parse_skills count", len(skills) == 3, skills)
check("parse_skills canonicalizes", "JavaScript" in skills, skills)

check("valid email", validate_email("aditya@example.com") == "aditya@example.com")
check("invalid email -> None", validate_email("bob@") is None)
check("empty email -> None", validate_email("") is None)

check("name title-cased", normalize_name("aditya rao") == "Aditya Rao")
check("name strips whitespace", normalize_name("  priya  ") == "Priya")
check("empty name -> None", normalize_name("") is None)

# ───────────────────── merger: identity matching ─────────────────────
print("\n-- merger: identity matching --")

rec_a = {"emails": ["aditya@gmail.com"], "full_name": "Aditya Rao", "_sources": ["recruiter_csv"]}
rec_b = {"emails": ["aditya@gmail.com"], "full_name": "Aditya R", "_sources": ["ats_json"]}
rec_c = {"emails": ["sneha@gmail.com"], "full_name": "Sneha Verma", "_sources": ["recruiter_csv"]}
rec_d = {"emails": [], "full_name": "Aditya Rao", "_sources": ["recruiter_notes"]}

check("same email -> match", _records_match(rec_a, rec_b))
check("different email -> no match", not _records_match(rec_a, rec_c))
check("same name, no email -> match", _records_match(rec_a, rec_d))

# ──────────────────────── _has_value helper ────────────────────────
print("\n-- _has_value (the bug fix) --")

check("empty-but-keyed dict is NOT a value",
      _has_value({"city": None, "region": None, "country": None}) is False)
check("dict with one real value IS a value",
      _has_value({"city": "Chennai", "region": None, "country": None}) is True)
check("empty list is not a value", _has_value([]) is False)
check("non-empty list is a value", _has_value(["Python"]) is True)
check("None is not a value", _has_value(None) is False)

# ────────────────────── merger: merge + canonical ──────────────────────
print("\n-- merger: merge + canonical --")

raw = [
    {
        "full_name": "Priya Nair", "emails": ["priya@yahoo.com"], "phones": ["+919876543211"],
        "location": {"city": "Chennai", "region": None, "country": "IN"},
        "links": {"linkedin": None, "github": None, "portfolio": None, "other": []},
        "headline": None, "years_experience": 3,
        "skills": [{"name": "React", "sources": ["recruiter_csv"]}],
        "experience": [{"company": "TCS", "title": "Senior Developer", "start": None, "end": None, "summary": None}],
        "education": [], "_sources": ["recruiter_csv"],
    },
    {
        "full_name": "Priya Nair", "emails": ["priya@yahoo.com"], "phones": [],
        "location": {"city": None, "region": None, "country": None},
        "links": {"linkedin": "https://linkedin.com/in/priyanair", "github": None, "portfolio": None, "other": []},
        "headline": "Frontend-focused engineer", "years_experience": None,
        "skills": [
            {"name": "React", "sources": ["recruiter_notes"]},
            {"name": "TypeScript", "sources": ["recruiter_notes"]},
        ],
        "experience": [], "education": [], "_sources": ["recruiter_notes"],
    },
]

merged = group_and_merge(raw)
check("merged into 1 candidate", len(merged) == 1, len(merged))

canonical = to_canonical(merged[0])
check("candidate_id present", canonical.get("candidate_id") is not None)
check("full_name correct", canonical.get("full_name") == "Priya Nair", canonical.get("full_name"))
check("email carried over", "priya@yahoo.com" in canonical.get("emails", []))
check("phone carried over", "+919876543211" in canonical.get("phones", []))
check("linkedin merged in from the second record", canonical["links"].get("linkedin") is not None)
check("skills unioned (React + TypeScript)", len(canonical["skills"]) == 2, canonical["skills"])
check("years_experience kept from whichever record had it", canonical.get("years_experience") == 3)
check("confidence > 0", canonical.get("overall_confidence", 0) > 0)

# regression test for the location-provenance bug: build a record where
# BOTH sources genuinely have no location data, and confirm "location"
# does not show up in provenance (it used to, because an all-None dict
# is still truthy in Python - see merger._has_value)
no_location_raw = [
    {
        "full_name": "Karan Mehta", "emails": ["karan@example.com"], "phones": [],
        "location": {"city": None, "region": None, "country": None},
        "links": {"linkedin": None, "github": None, "portfolio": None, "other": []},
        "headline": None, "years_experience": None, "skills": [], "experience": [],
        "education": [], "_sources": ["recruiter_csv"],
    },
]
no_loc_merged = group_and_merge(no_location_raw)
no_loc_canonical = to_canonical(no_loc_merged[0])
loc_fields = [p["field"] for p in no_loc_canonical["provenance"]]
check("no location data -> no 'location' in provenance", "location" not in loc_fields, loc_fields)

# ────────────────────────── projector ──────────────────────────
print("\n-- projector --")

config = {
    "fields": [
        {"path": "full_name", "type": "string", "required": True},
        {"path": "primary_email", "from": "emails[0]", "type": "string", "required": True},
        {"path": "phone", "from": "phones[0]", "type": "string", "normalize": "E164"},
        {"path": "skill_names", "from": "skills[].name", "type": "string[]"},
    ],
    "include_confidence": True,
    "include_provenance": False,
    "on_missing": "null",
}

projected = project(canonical, config)
check("full_name in projected output", "full_name" in projected)
check("primary_email pulled from emails[0]", projected.get("primary_email") == "priya@yahoo.com")
check("phone pulled from phones[0]", projected.get("phone") == "+919876543211")
check("skill_names is a list", isinstance(projected.get("skill_names"), list))
check("confidence included per config", "overall_confidence" in projected)
check("provenance excluded per config", "provenance" not in projected)

val_errors = validate_output(projected, config)
check("no validation errors", len(val_errors) == 0, val_errors)

# ─────────────────────────── edge cases ───────────────────────────
print("\n-- edge cases --")

garbage = [{"full_name": None, "emails": [], "phones": [], "location": {}, "links": {},
            "headline": None, "years_experience": None, "skills": [], "experience": [],
            "education": [], "_sources": ["recruiter_csv"]}]
m = group_and_merge(garbage)
c = to_canonical(m[0])
check("garbage record doesn't crash the pipeline", True)
check("garbage record still gets a candidate_id", c.get("candidate_id") is not None)
check("garbage record has low confidence", c.get("overall_confidence", 1) < 0.5)

from sources import read_csv
import tempfile, csv as csv_mod

with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False, newline="") as tmp:
    w = csv_mod.DictWriter(tmp, fieldnames=["name", "email", "phone", "current_company", "title"])
    w.writeheader()
    w.writerow({"name": "Test User", "email": "test@example.com", "phone": "9876543210",
                "current_company": "ACME", "title": "Dev"})
    tmp_path = tmp.name

recs = read_csv(tmp_path)
check("CSV read returns a record", len(recs) == 1, len(recs))
check("email validated from CSV row", "test@example.com" in recs[0]["emails"])
os.unlink(tmp_path)

# ─────────────────────────── summary ───────────────────────────
print(f"\n{'-' * 40}")
if not errors:
    print("all tests passed")
else:
    print(f"{len(errors)} test(s) failed: {errors}")
    sys.exit(1)
