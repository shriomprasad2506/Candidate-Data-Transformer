"""
app.py - small Flask server so the pipeline can be run from a browser
instead of the command line. The CLI (transform.py) is the "real" interface
this assignment asks for - this is just a nicer way to demo it.

Run: python app.py
Then open http://localhost:5000
"""

import os
import json
import tempfile
import logging
from flask import Flask, request, jsonify, render_template

from sources import read_csv, read_ats_json, read_github, read_recruiter_notes, read_pdf, read_docx
from merger import group_and_merge, to_canonical
from projector import project, validate_output

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024 * 1024  # 16MB

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def save_temp(file):
    suffix = "." + file.filename.rsplit(".", 1)[-1].lower()
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
    file.save(tmp.name)
    return tmp.name


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/transform", methods=["POST"])
def transform():
    all_raw = []
    logs = []
    temp_files = []

    try:
        if "csv" in request.files and request.files["csv"].filename:
            path = save_temp(request.files["csv"])
            temp_files.append(path)
            recs = read_csv(path)
            logs.append(f"CSV: {len(recs)} record(s) read")
            all_raw += recs

        if "ats" in request.files and request.files["ats"].filename:
            path = save_temp(request.files["ats"])
            temp_files.append(path)
            recs = read_ats_json(path)
            logs.append(f"ATS JSON: {len(recs)} record(s) read")
            all_raw += recs

        github_url = request.form.get("github", "").strip()
        if github_url:
            recs = read_github(github_url)
            logs.append(f"GitHub ({github_url}): {len(recs)} record(s) fetched")
            all_raw += recs

        if "notes" in request.files and request.files["notes"].filename:
            path = save_temp(request.files["notes"])
            temp_files.append(path)
            recs = read_recruiter_notes(path)
            logs.append(f"Recruiter notes: {len(recs)} record(s) read")
            all_raw += recs

        if "pdf" in request.files and request.files["pdf"].filename:
            path = save_temp(request.files["pdf"])
            temp_files.append(path)
            recs = read_pdf(path)
            logs.append(f"PDF resume: {len(recs)} record(s) read")
            all_raw += recs

        if "docx" in request.files and request.files["docx"].filename:
            path = save_temp(request.files["docx"])
            temp_files.append(path)
            recs = read_docx(path)
            logs.append(f"DOCX resume: {len(recs)} record(s) read")
            all_raw += recs

        if not all_raw:
            return jsonify({"error": "no sources provided - upload at least one file or enter a GitHub URL"}), 400

        logs.append(f"total raw records: {len(all_raw)}")

        merged = group_and_merge(all_raw)
        logs.append(f"merged into {len(merged)} unique candidate(s)")

        canonical_records = [to_canonical(m) for m in merged]

        config_json = request.form.get("config", "").strip()
        warnings = []

        if config_json:
            try:
                config = json.loads(config_json)
            except json.JSONDecodeError as e:
                return jsonify({"error": f"invalid config JSON: {e}"}), 400

            final_records = []
            for rec in canonical_records:
                projected = project(rec, config)
                errors = validate_output(projected, config)
                warnings += errors
                final_records.append(projected)
            logs.append("custom config applied")
        else:
            final_records = canonical_records

        return jsonify({
            "success": True,
            "logs": logs,
            "warnings": warnings,
            "count": len(final_records),
            "output": final_records,
        })

    except Exception as e:
        logger.exception("pipeline error")
        return jsonify({"error": str(e)}), 500

    finally:
        for path in temp_files:
            try:
                os.unlink(path)
            except OSError:
                pass


if __name__ == "__main__":
    print("\nrunning at http://localhost:5000\n")
    app.run(debug=True, port=5000)
