"""
normalizers.py

All the "make this messy string into one consistent format" logic lives here.
Phones, dates, skill names, emails, country codes.

Kept these separate from sources.py so I'm not repeating normalization code
in every single source reader.
"""

import re
import logging

logger = logging.getLogger(__name__)

# Mapping of common ways people write a skill -> the name we actually want
# Started this small and kept adding to it as I tested with different inputs.
# Not exhaustive, just covers what shows up in the sample data + common stuff.
SKILL_ALIASES = {
    "python": "Python", "python3": "Python", "py": "Python",
    "javascript": "JavaScript", "js": "JavaScript",
    "typescript": "TypeScript", "ts": "TypeScript",
    "react": "React", "reactjs": "React", "react.js": "React",
    "node": "Node.js", "nodejs": "Node.js", "node.js": "Node.js",
    "express": "Express.js", "expressjs": "Express.js",
    "mongodb": "MongoDB", "mongo": "MongoDB",
    "mysql": "MySQL", "sql": "SQL", "postgresql": "PostgreSQL", "postgres": "PostgreSQL",
    "html": "HTML", "html5": "HTML", "css": "CSS", "css3": "CSS",
    "java": "Java", "c++": "C++", "cpp": "C++", "c": "C",
    "go": "Go", "golang": "Go", "rust": "Rust",
    "django": "Django", "flask": "Flask",
    "docker": "Docker", "kubernetes": "Kubernetes", "k8s": "Kubernetes",
    "aws": "AWS", "azure": "Azure", "gcp": "GCP",
    "git": "Git", "github": "GitHub",
    "machine learning": "Machine Learning", "ml": "Machine Learning",
    "deep learning": "Deep Learning",
    "databricks": "Databricks", "pyspark": "PySpark", "spark": "Apache Spark",
    "rest": "REST APIs", "rest apis": "REST APIs", "restful": "REST APIs", "graphql": "GraphQL",
    "dsa": "Data Structures & Algorithms",
    "oop": "OOP",
}


def canonicalize_skill(raw):
    """python -> Python, js -> JavaScript, etc. Falls back to title-casing
    whatever we don't recognize instead of dropping it."""
    key = raw.strip().lower()
    if key in SKILL_ALIASES:
        return SKILL_ALIASES[key]
    return raw.strip().title()


def parse_skills(raw):
    """'Python, js, Docker' -> ['Python', 'JavaScript', 'Docker'], deduped."""
    if not raw or not raw.strip():
        return []
    parts = re.split(r"[,;|]", raw)
    seen = set()
    out = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        canon = canonicalize_skill(p)
        if canon.lower() not in seen:
            seen.add(canon.lower())
            out.append(canon)
    return out


def normalize_phone(raw, default_country="IN"):
    """Try to get a phone number into E.164 (+91XXXXXXXXXX format).
    Returns None if it just doesn't parse - we don't want to guess wrong here,
    a wrong phone number is worse than a missing one.

    default_country is IN since most of our sample candidates are India-based,
    but we still fall through to a couple other common ones in case the number
    already has its own country code in it.
    """
    if not raw or not raw.strip():
        return None

    try:
        import phonenumbers
    except ImportError:
        # crude fallback if the library isn't installed for some reason
        digits = re.sub(r"\D", "", raw)
        if len(digits) == 10:
            return f"+91{digits}"
        if len(digits) >= 10:
            return f"+{digits}"
        return None

    for country_hint in [None, default_country, "US", "GB"]:
        try:
            parsed = phonenumbers.parse(raw, country_hint)
            if phonenumbers.is_valid_number(parsed):
                return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
        except Exception:
            continue

    logger.warning(f"couldn't normalize phone: {raw!r}")
    return None


_MONTHS = {
    "jan": "01", "feb": "02", "mar": "03", "apr": "04", "may": "05", "jun": "06",
    "jul": "07", "aug": "08", "sep": "09", "oct": "10", "nov": "11", "dec": "12",
}


def normalize_date(raw):
    """Turn whatever date format shows up into YYYY-MM. Handles 'present'/'current'
    by returning None (still working there = no end date)."""
    if raw is None:
        return None
    s = str(raw).strip().lower()
    if not s or s in ("present", "current", "now", "ongoing"):
        return None

    # month name somewhere in the string, e.g. "Jan 2026"
    for abbr, num in _MONTHS.items():
        if abbr in s:
            year = re.search(r"(\d{4})", s)
            if year:
                return f"{year.group(1)}-{num}"

    # already YYYY-MM or YYYY-MM-DD
    m = re.match(r"(\d{4})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"

    # MM/YYYY
    m = re.match(r"(\d{1,2})/(\d{4})", s)
    if m:
        return f"{m.group(2)}-{m.group(1).zfill(2)}"

    # just a year
    m = re.match(r"^(\d{4})$", s)
    if m:
        return m.group(1)

    return None


def normalize_name(raw):
    if not raw or not raw.strip():
        return None
    return " ".join(raw.strip().title().split())


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def validate_email(raw):
    """Returns the cleaned email if it looks valid, else None.
    We're intentionally strict here - a half-typed email like 'bob@' is
    worse than treating it as missing."""
    if not raw or not raw.strip():
        return None
    e = raw.strip().lower()
    return e if _EMAIL_RE.match(e) else None


COUNTRY_ALIASES = {
    "in": "IN", "india": "IN",
    "us": "US", "usa": "US", "united states": "US", "america": "US",
    "uk": "GB", "united kingdom": "GB", "england": "GB",
    "ca": "CA", "canada": "CA",
    "au": "AU", "australia": "AU",
    "sg": "SG", "singapore": "SG",
    "de": "DE", "germany": "DE",
}


def normalize_country(raw):
    if not raw or not raw.strip():
        return None
    key = raw.strip().lower()
    return COUNTRY_ALIASES.get(key, raw.strip().upper()[:2])
