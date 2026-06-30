#!/usr/bin/env python3
"""
transform.py - CLI entry point for the candidate data transformer.

  python transform.py --csv sample_inputs/recruiter.csv --ats sample_inputs/ats_blob.json
  python transform.py --csv ... --config sample_inputs/config.json --output output/result.json
  python transform.py --csv ... --pretty          (just print, don't write a file)

Run `python transform.py --help` for the full flag list.
"""

import argparse
import json
import logging
import os
import sys

from sources import read_csv, read_ats_json, read_github, read_recruiter_notes, read_pdf, read_docx
from merger import group_and_merge, to_canonical
from projector import project, validate_output

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
logger = logging.getLogger(__name__)


def load_config(path):
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        logger.error(f"couldn't load config file: {e}")
        return None


def run_pipeline(args):
    all_raw = []

    if args.csv:
        logger.info(f"reading CSV: {args.csv}")
        recs = read_csv(args.csv)
        logger.info(f"  -> {len(recs)} record(s)")
        all_raw += recs

    if args.ats:
        logger.info(f"reading ATS JSON: {args.ats}")
        recs = read_ats_json(args.ats)
        logger.info(f"  -> {len(recs)} record(s)")
        all_raw += recs

    if args.github:
        for url in args.github:
            logger.info(f"fetching GitHub: {url}")
            recs = read_github(url)
            logger.info(f"  -> {len(recs)} record(s)")
            all_raw += recs

    if args.notes:
        logger.info(f"reading recruiter notes: {args.notes}")
        recs = read_recruiter_notes(args.notes)
        logger.info(f"  -> {len(recs)} record(s)")
        all_raw += recs

    if args.pdf:
        for path in args.pdf:
            logger.info(f"reading PDF resume: {path}")
            recs = read_pdf(path)
            logger.info(f"  -> {len(recs)} record(s)")
            all_raw += recs

    if args.docx:
        for path in args.docx:
            logger.info(f"reading DOCX resume: {path}")
            recs = read_docx(path)
            logger.info(f"  -> {len(recs)} record(s)")
            all_raw += recs

    if not all_raw:
        logger.error("no records read - need at least one source")
        sys.exit(1)

    logger.info(f"\ntotal raw records: {len(all_raw)}")
    logger.info("merging records by identity...")
    merged = group_and_merge(all_raw)
    logger.info(f"  -> {len(merged)} unique candidate(s)")

    canonical_records = [to_canonical(m) for m in merged]

    config = load_config(args.config)
    if not config:
        return canonical_records

    logger.info(f"applying config: {args.config}")
    final_records = []
    for rec in canonical_records:
        projected = project(rec, config)
        errors = validate_output(projected, config)
        if errors:
            logger.warning(f"validation issues for {rec.get('candidate_id')}: {'; '.join(errors)}")
        final_records.append(projected)
    return final_records


def main():
    parser = argparse.ArgumentParser(description="Multi-source candidate data transformer")

    src = parser.add_argument_group("sources (need at least 1 structured + 1 unstructured)")
    src.add_argument("--csv", metavar="FILE", help="recruiter CSV export")
    src.add_argument("--ats", metavar="FILE", help="ATS JSON blob")
    src.add_argument("--github", metavar="URL", nargs="+", help="GitHub profile URL(s)")
    src.add_argument("--notes", metavar="FILE", help="recruiter notes .txt")
    src.add_argument("--pdf", metavar="FILE", nargs="+", help="resume PDF(s)")
    src.add_argument("--docx", metavar="FILE", nargs="+", help="resume DOCX(s)")

    parser.add_argument("--config", metavar="FILE", help="runtime config JSON for custom output shape")

    out = parser.add_argument_group("output")
    out.add_argument("--output", metavar="FILE", default="output/result.json")
    out.add_argument("--pretty", action="store_true", help="print to terminal instead of writing a file")
    out.add_argument("--quiet", action="store_true")

    args = parser.parse_args()
    if args.quiet:
        logging.disable(logging.WARNING)

    if not any([args.csv, args.ats, args.github, args.notes, args.pdf, args.docx]):
        parser.print_help()
        print("\nneed at least one source: --csv, --ats, --github, --notes, --pdf, or --docx")
        sys.exit(1)

    records = run_pipeline(args)
    output_json = json.dumps(records, indent=2, ensure_ascii=False)

    if args.pretty:
        print(output_json)
    else:
        out_dir = os.path.dirname(args.output) or "."
        os.makedirs(out_dir, exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(output_json)
        logger.info(f"\nwritten to {args.output} ({len(records)} candidate profile(s))")

    return records


if __name__ == "__main__":
    main()
