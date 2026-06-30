"""
projector.py

This is the "custom output config" part of the assignment - takes the
canonical record (fixed shape) and reshapes it into whatever the config
asks for, without touching the engine itself. Field renaming, picking a
subset of fields, re-normalizing values, deciding what happens when
something requested isn't there.

Config shape, see sample_inputs/config.json for a full example:
{
  "fields": [
    {"path": "output_key", "from": "canonical.path", "normalize": "...", "required": true}
  ],
  "include_confidence": true,
  "include_provenance": false,
  "on_missing": "null" | "omit" | "error"
}
"""

import re
import logging

logger = logging.getLogger(__name__)


def _get_nested(record, path):
    """Resolves a few path styles:
      'emails[0]'        -> record['emails'][0]
      'skills[].name'     -> [s['name'] for s in record['skills']]
      'location.country'  -> record['location']['country']
    """
    list_match = re.match(r"^(\w+)\[\]\.(\w+)$", path)
    if list_match:
        arr_key, sub_key = list_match.groups()
        arr = record.get(arr_key, [])
        return [item.get(sub_key) for item in arr if isinstance(item, dict) and item.get(sub_key)]

    indexed_match = re.match(r"^(\w+)\[(\d+)\]$", path)
    if indexed_match:
        arr_key, idx = indexed_match.group(1), int(indexed_match.group(2))
        arr = record.get(arr_key, [])
        return arr[idx] if isinstance(arr, list) and len(arr) > idx else None

    val = record
    for part in path.split("."):
        val = val.get(part) if isinstance(val, dict) else None
    return val


def _apply_normalize(value, normalize):
    if not normalize or value is None:
        return value

    if normalize == "E164":
        from normalizers import normalize_phone
        return [normalize_phone(v) for v in value] if isinstance(value, list) else normalize_phone(str(value))

    if normalize == "canonical":
        from normalizers import canonicalize_skill
        return [canonicalize_skill(str(v)) for v in value] if isinstance(value, list) else canonicalize_skill(str(value))

    if normalize == "lowercase":
        return [str(v).lower() for v in value] if isinstance(value, list) else str(value).lower()

    if normalize == "uppercase":
        return [str(v).upper() for v in value] if isinstance(value, list) else str(value).upper()

    return value


def _is_empty(value):
    """Same idea as merger._has_value - an all-None dict like
    {city: None, region: None, country: None} should count as 'missing'
    for the on_missing policy, not as present-but-weird. Without this check,
    requesting a 'location' field on a candidate with no location data would
    silently return the empty dict instead of going through null/omit/error."""
    if value is None or value == [] or value == "":
        return True
    if isinstance(value, dict):
        return not any(v for v in value.values())
    return False


def _handle_missing(on_missing, field_name, required):
    if on_missing == "omit":
        return "__OMIT__"
    if on_missing == "error":
        raise ValueError(f"required field '{field_name}' is missing from the canonical record")
    return None  # default: "null"


def project(canonical, config):
    fields = config.get("fields", [])
    include_confidence = config.get("include_confidence", True)
    include_provenance = config.get("include_provenance", True)
    on_missing = config.get("on_missing", "null")

    output = {}

    for field_spec in fields:
        out_key = field_spec.get("path")
        if not out_key:
            continue
        src_path = field_spec.get("from", out_key)
        required = field_spec.get("required", False)
        normalize = field_spec.get("normalize")

        value = _get_nested(canonical, src_path)
        if value is not None:
            value = _apply_normalize(value, normalize)

        if _is_empty(value):
            value = _handle_missing(on_missing, out_key, required)

        if value == "__OMIT__":
            continue

        output[out_key] = value

    if "candidate_id" not in output:
        output["candidate_id"] = canonical.get("candidate_id")

    if include_confidence:
        output["overall_confidence"] = canonical.get("overall_confidence")
    if include_provenance:
        output["provenance"] = canonical.get("provenance", [])

    return output


def validate_output(output, config):
    """Checks the projected output against what the config asked for.
    Returns a list of problems found (empty list = all good). We log these
    as warnings rather than crashing the pipeline - a malformed config
    shouldn't take down a run that produced otherwise-valid data."""
    errors = []
    for field_spec in config.get("fields", []):
        key = field_spec.get("path")
        if not key:
            continue
        required = field_spec.get("required", False)
        expected_type = field_spec.get("type", "string")
        val = output.get(key)

        if required and (val is None or val == "" or val == []):
            errors.append(f"missing required field: '{key}'")
            continue
        if val is None:
            continue

        if expected_type == "string" and not isinstance(val, str):
            errors.append(f"'{key}' should be a string, got {type(val).__name__}")
        elif expected_type == "string[]" and not isinstance(val, list):
            errors.append(f"'{key}' should be a list, got {type(val).__name__}")
        elif expected_type == "number" and not isinstance(val, (int, float)):
            errors.append(f"'{key}' should be a number, got {type(val).__name__}")

    return errors
