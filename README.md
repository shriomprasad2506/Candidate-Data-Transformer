# Multi-Source Candidate Data Transformer
**Eightfold Engineering Intern Assignment — Jul-Dec 2026**

Takes candidate data from a bunch of different messy sources, normalizes it, merges
duplicate records for the same person, and spits out one clean canonical JSON profile
per candidate.

---

## Quick start

```bash
# 1. clone and install
git clone <your-repo-url>
cd candidate-transformer
pip install -r requirements.txt

# 2. run on the sample inputs
python transform.py \
  --csv sample_inputs/recruiter.csv \
  --ats sample_inputs/ats_blob.json \
  --notes sample_inputs/recruiter_notes.txt \
  --output output/result.json

# 3. same thing but with a custom output shape
python transform.py \
  --csv sample_inputs/recruiter.csv \
  --ats sample_inputs/ats_blob.json \
  --notes sample_inputs/recruiter_notes.txt \
  --config sample_inputs/config.json \
  --output output/result_custom_config.json

# 4. just print to terminal, don't write a file
python transform.py --csv sample_inputs/recruiter.csv --ats sample_inputs/ats_blob.json --pretty

# 5. run the tests
python tests.py

# 6. (optional) the browser UI - mostly built this so it's easier to demo
python app.py   # then open http://localhost:5000
```

---

## Pipeline

```
sources -> extract -> normalize -> merge -> confidence -> project -> validate -> output
```

| Stage | What happens |
|---|---|
| extract | each source-specific reader turns its file/URL into a common internal record shape |
| normalize | phones -> E.164, dates -> YYYY-MM, skill names -> canonical, emails validated |
| merge | group records that are the same person (email match, then name match); trust-ranked source wins on conflicts |
| confidence | scored 0-1 from how many sources agree + how many fields are actually filled in |
| project | optional - apply a runtime config to reshape/rename/subset the output |
| validate | check required fields and types, log warnings, never crash |

---

## Sources

### Structured (need at least one)
| Flag | What it reads |
|---|---|
| `--csv FILE` | recruiter CSV export (columns: name, email, phone, current_company, title) |
| `--ats FILE` | ATS JSON blob - field names don't match our schema, we map known aliases |

### Unstructured (need at least one)
| Flag | What it reads |
|---|---|
| `--github URL [URL ...]` | public GitHub profile - name, bio, location, top languages, via REST API |
| `--notes FILE` | recruiter free-text notes (.txt), regex-extracted |
| `--pdf FILE [FILE ...]` | resume PDF, text pulled via pdfplumber |
| `--docx FILE [FILE ...]` | resume DOCX, text pulled via python-docx |

---

## Output schema

```json
{
  "candidate_id": "cand_8f482a7f0949",
  "full_name": "Aditya Rao",
  "emails": ["aditya.rao99@gmail.com"],
  "phones": ["+919876543210"],
  "location": { "city": "Bengaluru", "region": null, "country": "IN" },
  "links": { "linkedin": "...", "github": "...", "portfolio": null, "other": [] },
  "headline": "Full-stack developer with 1.5+ years building backend APIs and React frontends.",
  "years_experience": 1.5,
  "skills": [
    { "name": "Python", "confidence": 0.9, "sources": ["ats_json", "recruiter_notes"] }
  ],
  "experience": [
    { "company": "Infosys", "title": "Software Engineer", "start": "2024-07", "end": null, "summary": null }
  ],
  "education": [
    { "institution": "Siliguri Institute of Technology", "degree": "B.Tech", "field": "Computer Science", "end_year": 2024 }
  ],
  "provenance": [
    { "field": "full_name", "source": "ats_json", "method": "highest_trust_wins" }
  ],
  "overall_confidence": 1.0
}
```

---

## Custom output config

Pass `--config config.json` to reshape the output without touching the engine itself.

```json
{
  "fields": [
    { "path": "full_name", "type": "string", "required": true },
    { "path": "primary_email", "from": "emails[0]", "type": "string", "required": true },
    { "path": "phone", "from": "phones[0]", "normalize": "E164" },
    { "path": "skills", "from": "skills[].name", "normalize": "canonical" }
  ],
  "include_confidence": true,
  "include_provenance": false,
  "on_missing": "null"
}
```

- `from` — path into the canonical record (`field[0]`, `field[].subkey`)
- `normalize` — `"E164"` for phones, `"canonical"` for skills
- `on_missing` — `"null"` (default) | `"omit"` | `"error"`
- `include_confidence` / `include_provenance` — toggle these fields on/off

---

## Merge / conflict resolution

1. **Identity match** — same email -> same person. No shared email but same name (case/order-insensitive) -> probably same person.
2. **Source trust**, higher wins on conflict:
   `ats_json (5) > recruiter_csv (4) > github_api / resume (3) > recruiter_notes (2)`
3. **List fields** (emails, phones, skills) -> union, deduplicated.
4. **Scalar fields** (name, headline) -> higher-trust source wins; ties keep the existing value.

---

## Confidence score

```
score = min(num_sources * 0.15, 0.45) + (filled_fields / 8) * 0.55
```
capped at 1.0. The 8 fields counted: name, emails, phones, country, headline, skills, experience, education.

---

## Bug found + fixed while reviewing

`location` (and any dict-shaped field) was showing up in `provenance` even when every value
inside it was `None` — e.g. `{"city": null, "region": null, "country": null}` would still get
a provenance entry, because a dict with keys is "truthy" in Python regardless of what's inside it.

Fixed with a `_has_value()` check in `merger.py` (and the matching `_is_empty()` in
`projector.py` for the `on_missing` policy) that actually looks at whether any value inside
the dict is non-null before counting the field as present. There's a regression test for this
in `tests.py` (`no location data -> no 'location' in provenance`).

---

## Edge cases handled

| Case | Behaviour |
|---|---|
| missing/empty field | stays `null`, never invented |
| invalid email (`bob@`) | dropped |
| dict field where every value is null (e.g. empty location) | not claimed in provenance / not treated as "present" by on_missing |
| unparseable phone | returns `null`, logs a warning, doesn't crash |
| garbage/blank CSV row | produces a low-confidence record instead of crashing the run |
| same person across 3 sources | merged into one profile |
| unknown skill name | title-cased as-is, not dropped |

---

## Project structure

```
candidate-transformer/
├── transform.py          # CLI entry point
├── app.py                 # optional Flask UI
├── sources.py             # one reader per source type
├── normalizers.py         # phone / date / skill / email / name normalization
├── merger.py               # identity matching, merge, canonical conversion
├── projector.py            # runtime config -> reshaped output + validation
├── tests.py                 # unit + integration tests
├── requirements.txt
├── templates/index.html
└── sample_inputs/
    ├── recruiter.csv
    ├── ats_blob.json
    ├── recruiter_notes.txt
    └── config.json
```

---

## Notes / things I'd do differently with more time

- Name matching is exact (after normalizing case/word order) on purpose — fuzzy matching
  (e.g. "Jon" vs "John") would catch more true duplicates but also risks merging two
  different people, which felt like the worse failure mode for a hiring pipeline.
- LinkedIn isn't in the CLI flags since live scraping violates their ToS — would need an
  official export file as input instead, didn't have time to wire that up properly.
- Resume parsing is regex/heuristic-based, not NLP. Works fine on the standard resume layout
  (name at top, clearly labeled sections) but isn't going to handle a wildly unconventional format.

---

## Requirements

Python 3.10+, see `requirements.txt`.
