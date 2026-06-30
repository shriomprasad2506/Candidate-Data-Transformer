"""
sources.py

One function per source type. Each one reads a file (or hits an API for
GitHub) and turns it into a list of "raw record" dicts that all look the
same shape, regardless of what format they came from originally.

That common shape is _empty_record() below - this is the thing that makes
the merge step possible later, since merger.py doesn't need to know or care
which source a record came from to combine two of them.
"""

import csv
import json
import re
import logging
import requests

from normalizers import (
    normalize_name, validate_email, normalize_phone,
    normalize_date, parse_skills, normalize_country, canonicalize_skill,
)

logger = logging.getLogger(__name__)

SOURCE_CSV = "recruiter_csv"
SOURCE_ATS = "ats_json"
SOURCE_GITHUB = "github_api"
SOURCE_NOTES = "recruiter_notes"
SOURCE_PDF = "resume_pdf"
SOURCE_DOCX = "resume_docx"


def _empty_record():
    return {
        "full_name": None,
        "emails": [],
        "phones": [],
        "location": {"city": None, "region": None, "country": None},
        "links": {"linkedin": None, "github": None, "portfolio": None, "other": []},
        "headline": None,
        "years_experience": None,
        "skills": [],
        "experience": [],
        "education": [],
        "_sources": [],
    }


# ---------- 1. Recruiter CSV ----------

def read_csv(filepath):
    """Expected columns: name, email, phone, current_company, title (case-insensitive).
    Each row that fails to parse is skipped (and logged) instead of taking down
    the whole file - one bad row in a 500-row CSV shouldn't kill the run."""
    records = []
    try:
        with open(filepath, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for i, row in enumerate(reader, start=2):  # row 1 is the header
                try:
                    row = {k.strip().lower(): (v or "").strip() for k, v in row.items()}
                    rec = _empty_record()
                    rec["full_name"] = normalize_name(row.get("name", ""))

                    email = validate_email(row.get("email", ""))
                    if email:
                        rec["emails"].append(email)

                    phone = normalize_phone(row.get("phone", ""))
                    if phone:
                        rec["phones"].append(phone)

                    company = row.get("current_company", "")
                    title = row.get("title", "")
                    if company or title:
                        rec["experience"].append({
                            "company": company or None,
                            "title": title or None,
                            "start": None, "end": None, "summary": None,
                        })

                    rec["_sources"].append(SOURCE_CSV)
                    records.append(rec)
                except Exception as e:
                    logger.warning(f"CSV row {i} skipped, couldn't parse: {e}")
    except Exception as e:
        logger.error(f"couldn't read CSV {filepath}: {e}")
    return records


# ---------- 2. ATS JSON blob ----------
# This one's annoying because every ATS vendor names their fields differently.
# I just check a few common aliases for each field rather than building a
# whole config-driven mapper - felt like overkill for the time we have.

def read_ats_json(filepath):
    records = []
    try:
        with open(filepath, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data = [data]

        for item in data:
            rec = _empty_record()
            rec["full_name"] = normalize_name(item.get("applicant_name") or item.get("name") or "")

            for key in ["contact_email", "email", "emails"]:
                val = item.get(key)
                vals = val if isinstance(val, list) else [val] if val else []
                for v in vals:
                    e = validate_email(str(v))
                    if e and e not in rec["emails"]:
                        rec["emails"].append(e)

            for key in ["contact_phone", "phone", "phones"]:
                val = item.get(key)
                vals = val if isinstance(val, list) else [val] if val else []
                for v in vals:
                    p = normalize_phone(str(v))
                    if p and p not in rec["phones"]:
                        rec["phones"].append(p)

            rec["location"]["city"] = item.get("location_city") or None
            rec["location"]["country"] = normalize_country(item.get("location_country") or "")

            li = item.get("linkedin_url", "")
            if li and "linkedin" in li:
                rec["links"]["linkedin"] = li.strip()
            gh = item.get("github_url", "")
            if gh and "github" in gh:
                rec["links"]["github"] = gh.strip()

            for skill_name in parse_skills(item.get("skills_raw", "")):
                rec["skills"].append({"name": skill_name, "sources": [SOURCE_ATS]})

            for job in item.get("work_history", []):
                rec["experience"].append({
                    "company": job.get("employer") or job.get("company"),
                    "title": job.get("position") or job.get("title"),
                    "start": normalize_date(job.get("from") or job.get("start")),
                    "end": normalize_date(job.get("to") or job.get("end")),
                    "summary": job.get("summary"),
                })

            for edu in item.get("education_history", []):
                rec["education"].append({
                    "institution": edu.get("school") or edu.get("institution"),
                    "degree": edu.get("degree"),
                    "field": edu.get("major") or edu.get("field"),
                    "end_year": edu.get("grad_year") or edu.get("end_year"),
                })

            headline = item.get("summary") or item.get("headline") or None
            rec["headline"] = headline.strip() if headline and headline.strip() else None

            rec["_sources"].append(SOURCE_ATS)
            records.append(rec)

    except Exception as e:
        logger.error(f"couldn't read ATS JSON {filepath}: {e}")
    return records


# ---------- 3. GitHub profile (public REST API, no auth needed) ----------

def read_github(url):
    records = []
    match = re.search(r"github\.com/([^/\s?]+)", url)
    if not match:
        logger.warning(f"couldn't pull a username out of: {url}")
        return []
    username = match.group(1)

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "candidate-transformer"}

    try:
        resp = requests.get(f"https://api.github.com/users/{username}", headers=headers, timeout=10)
        resp.raise_for_status()
        profile = resp.json()
    except requests.exceptions.RequestException as e:
        logger.error(f"GitHub API call failed for {username}: {e}")
        return []

    rec = _empty_record()
    rec["full_name"] = normalize_name(profile.get("name") or username)

    email = validate_email(profile.get("email") or "")
    if email:
        rec["emails"].append(email)

    bio = (profile.get("bio") or "").strip()
    rec["headline"] = bio or None

    loc = (profile.get("location") or "").strip()
    rec["location"]["city"] = loc.split(",")[0].strip() if loc else None

    rec["links"]["github"] = f"https://github.com/{username}"
    blog = (profile.get("blog") or "").strip()
    if blog:
        rec["links"]["portfolio"] = blog

    # use top languages across recent repos as a rough skill signal
    try:
        repos_resp = requests.get(
            f"https://api.github.com/users/{username}/repos?per_page=30&sort=updated",
            headers=headers, timeout=10,
        )
        lang_counts = {}
        if repos_resp.ok:
            for repo in repos_resp.json():
                lang = repo.get("language")
                if lang:
                    lang_counts[lang] = lang_counts.get(lang, 0) + 1
        top_langs = sorted(lang_counts, key=lambda l: lang_counts[l], reverse=True)[:5]
        for lang in top_langs:
            rec["skills"].append({"name": canonicalize_skill(lang), "sources": [SOURCE_GITHUB]})
    except Exception as e:
        logger.warning(f"GitHub repos fetch failed (non-fatal): {e}")

    rec["_sources"].append(SOURCE_GITHUB)
    records.append(rec)
    return records


# ---------- 4. Recruiter notes (.txt) ----------
# Free text, so this is all regex-based "look for a line that says X: Y".
# Multiple candidates in one file can be separated with a line of ---

def read_recruiter_notes(filepath):
    records = []
    try:
        with open(filepath, encoding="utf-8") as f:
            content = f.read()

        for block in re.split(r"\n\s*---+\s*\n", content):
            block = block.strip()
            if not block:
                continue

            rec = _empty_record()

            m = re.search(r"(?:candidate|name)\s*:\s*(.+)", block, re.IGNORECASE)
            if m:
                rec["full_name"] = normalize_name(m.group(1))

            for raw_email in re.findall(r"[\w.\-]+@[\w\-]+\.[a-zA-Z]{2,}", block):
                e = validate_email(raw_email)
                if e and e not in rec["emails"]:
                    rec["emails"].append(e)

            m = re.search(r"(?:phone|mobile)\s*:\s*([+\d\s\-()]+)", block, re.IGNORECASE)
            if m:
                p = normalize_phone(m.group(1).strip())
                if p:
                    rec["phones"].append(p)

            m = re.search(r"(https?://(?:www\.)?linkedin\.com/in/[^\s]+)", block, re.IGNORECASE)
            if m:
                rec["links"]["linkedin"] = m.group(1).strip()

            m = re.search(r"(https?://(?:www\.)?github\.com/[^\s]+)", block, re.IGNORECASE)
            if m:
                rec["links"]["github"] = m.group(1).strip()

            m = re.search(r"skills?\s*(?:mentioned|known)?\s*:\s*(.+)", block, re.IGNORECASE)
            if m:
                for skill_name in parse_skills(m.group(1)):
                    rec["skills"].append({"name": skill_name, "sources": [SOURCE_NOTES]})

            m = re.search(r"(\d+)\s*\+?\s*years?\s+(?:of\s+)?experience", block, re.IGNORECASE)
            if m:
                rec["years_experience"] = int(m.group(1))

            m = re.search(r"currently\s+at\s+([^.\n,]+)", block, re.IGNORECASE)
            if m:
                rec["experience"].append({
                    "company": m.group(1).strip(), "title": None,
                    "start": None, "end": None, "summary": None,
                })

            rec["_sources"].append(SOURCE_NOTES)
            records.append(rec)

    except Exception as e:
        logger.error(f"couldn't read notes file {filepath}: {e}")
    return records


# ---------- 5 & 6. Resume PDF / DOCX ----------
# Both just get turned into plain text and then parsed the same way -
# resumes don't have a fixed structure so this is mostly best-effort regex.

def read_pdf(filepath):
    try:
        import pdfplumber
    except ImportError:
        logger.error("pdfplumber isn't installed - pip install pdfplumber")
        return []
    try:
        with pdfplumber.open(filepath) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        return _parse_resume_text(text, SOURCE_PDF)
    except Exception as e:
        logger.error(f"couldn't read PDF {filepath}: {e}")
        return []


def read_docx(filepath):
    try:
        import docx
    except ImportError:
        logger.error("python-docx isn't installed - pip install python-docx")
        return []
    try:
        doc = docx.Document(filepath)
        text = "\n".join(para.text for para in doc.paragraphs)
        return _parse_resume_text(text, SOURCE_DOCX)
    except Exception as e:
        logger.error(f"couldn't read DOCX {filepath}: {e}")
        return []


def _parse_resume_text(text, source_label):
    rec = _empty_record()

    for raw_email in re.findall(r"[\w.\-]+@[\w\-]+\.[a-zA-Z]{2,}", text):
        e = validate_email(raw_email)
        if e and e not in rec["emails"]:
            rec["emails"].append(e)

    for raw_phone in re.findall(r"[+(]?[\d\s\-().]{8,18}", text):
        p = normalize_phone(raw_phone.strip())
        if p and p not in rec["phones"]:
            rec["phones"].append(p)

    m = re.search(r"linkedin\.com/in/([^\s/]+)", text, re.IGNORECASE)
    if m:
        rec["links"]["linkedin"] = f"https://linkedin.com/in/{m.group(1)}"

    m = re.search(r"github\.com/([^\s/]+)", text, re.IGNORECASE)
    if m:
        rec["links"]["github"] = f"https://github.com/{m.group(1)}"

    m = re.search(r"(\d+)\s*\+?\s*years?\s+(?:of\s+)?experience", text, re.IGNORECASE)
    if m:
        rec["years_experience"] = int(m.group(1))

    # first line that isn't an email/phone/link is probably the name -
    # not bulletproof but works fine on the standard "name at the top" layout
    for line in text.splitlines():
        line = line.strip()
        if not line or "@" in line or re.search(r"http|linkedin|github", line, re.IGNORECASE):
            continue
        words = line.split()
        if 2 <= len(words) <= 5:
            rec["full_name"] = normalize_name(line)
            break

    rec["_sources"].append(source_label)
    return [rec]
