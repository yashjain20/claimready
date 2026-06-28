"""
pipeline.py — wound care billing pipeline.

Loads cached patient data, extracts wound fields from clinical notes and
structured assessments, routes each patient, and writes data/results.json.
"""

import json
import os
import re
from datetime import date, datetime

from fast_fetcher import load_all_patient_data

DATA_DIR = "data"
RESULTS_PATH = os.path.join(DATA_DIR, "results.json")


# -- Shared lookups --

WOUND_PREFIXES = (
    "L89",                                    # pressure ulcer
    "E10.6", "E11.6",                         # diabetic foot ulcer
    "I83",                                    # venous stasis
    "L97",                                    # arterial / lower-limb chronic ulcer
    "T81.4",                                  # surgical site infection
    "L02", "L03",                             # abscess / cellulitis
    "T20", "T21", "T22", "T23", "T24", "T25",  # burns
    "I70.23", "I70.24", "I70.25",             # atherosclerosis with ulceration
    "T81.3",                                  # disruption of surgical wound
)

# Body locations recognised in prose notes.
_BODY_PARTS = (
    r"(buttock|hip|heel|sacrum|coccyx|ankle|foot|toe|leg|thigh|shoulder|"
    r"elbow|knee|back|trochanter|malleolus|ischium|abdomen|chest|arm|hand|"
    r"finger|groin|forearm|calf|shin|wrist|scalp)"
)
_LOC_RE = re.compile(r"\b(left|right|l|r)?\.?\s*" + _BODY_PARTS + r"\b", re.I)


# -- Field mappers --

def map_wound_type(text):
    """Map free text to a canonical wound_type."""
    if not text:
        return None
    t = text.lower()
    checks = [
        (r"diabetic foot ulcer", "diabetic_foot_ulcer"),
        (r"\bdfu\b", "diabetic_foot_ulcer"),
        (r"venous stasis", "venous_stasis_ulcer"),
        (r"\bvsu\b", "venous_stasis_ulcer"),
        (r"venous", "venous_stasis_ulcer"),
        (r"arterial", "arterial_ulcer"),
        (r"surgical site", "surgical_site_infection"),
        (r"abscess", "abscess"),
        (r"burn", "burn"),
        (r"pressure ulcer", "pressure_ulcer"),
        (r"\bp\.u\.", "pressure_ulcer"),
        (r"\bpu\b", "pressure_ulcer"),
    ]
    for pattern, value in checks:
        if re.search(pattern, t):
            return value
    return None


def extract_drainage(text):
    """Map drainage amount words. Type words (serosanguineous, purulent, etc.) are ignored."""
    if not text:
        return None
    t = text.lower()
    if re.search(r"\b(heavy|large|copious)\b", t):
        return "heavy"
    if re.search(r"\b(moderate|mod)\b", t):
        return "moderate"
    if re.search(r"\b(minimal|min|slight|light|scant)\b", t):
        return "light"
    if re.search(r"\b(none|dry)\b", t) or "no drainage" in t:
        return "none"
    return None


def normalize_location(text):
    """Find a body location in text and normalize L/R to Left/Right."""
    if not text:
        return None
    match = _LOC_RE.search(text)
    if not match:
        return None
    side = match.group(1)
    part = match.group(2).lower()
    prefix = ""
    if side:
        s = side.lower().rstrip(".")
        if s in ("l", "left"):
            prefix = "Left "
        elif s in ("r", "right"):
            prefix = "Right "
    return prefix + part


# -- Format detection --

def detect_format(text):
    if not text:
        return "llm"
    if "Wound Status:" in text and "Measures" in text:
        return "envive_structured"
    if re.search(r"\d+\.?\d*\s*x\s*\d+\.?\d*", text, re.I):
        return "prose"
    return "llm"


# -- Assessment raw_json parsers --
# The API returns two shapes:
#
#   WOUND_INFO section — narrative text:
#     {"sections": [{"sectionName": "WOUND_INFO",
#                    "questions": [{"question": "Wound narrative", "answer": "..."}]}]}
#
#   Structured sections:
#     {"sections": [{"sectionName": "LOCATION", ...},
#                   {"sectionName": "WOUND", ...},
#                   {"sectionName": "DRAINAGE", ...}]}

_WOUND_TYPE_MAP = {
    "pressure ulcer": "pressure_ulcer",
    "pressure":       "pressure_ulcer",
    "diabetic":       "diabetic_foot_ulcer",
    "venous":         "venous_stasis_ulcer",
    "arterial":       "arterial_ulcer",
    "surgical":       "surgical_site_infection",
    "abscess":        "abscess",
    "burn":           "burn",
}


def _map_assessment_wound_type(text):
    if not text:
        return None
    t = text.strip().lower()
    for key, val in _WOUND_TYPE_MAP.items():
        if key in t:
            return val
    return map_wound_type(text)


def _map_assessment_stage(text):
    if not text:
        return None
    t = text.strip()
    if t.upper() == "N/A" or t.lower() == "unstageable":
        return "unstageable"
    m = re.search(r"(\d+)", t)
    return m.group(1) if m else None


def _map_assessment_drainage(text):
    """Drainage Amount field — normalise to canonical amount."""
    if not text:
        return None
    t = text.strip().lower()
    if t in ("heavy", "large", "copious"):
        return "heavy"
    if t in ("moderate", "mod"):
        return "moderate"
    if t in ("light", "minimal", "min", "slight", "scant"):
        return "light"
    if t in ("none", "dry", "no"):
        return "none"
    return extract_drainage(text)


def _questions_to_dict(questions):
    return {q.get("question", ""): q.get("answer") for q in (questions or [])}


def _parse_wound_narrative(text):
    """
    Parse the slash-delimited wound narrative, e.g.:
        "Abscess to Right cervical / Measures 1.4 cm x 1.2 cm / Stage: N/A / Drainage: serous, light"
    """
    if not text:
        return None

    # Drop optional leading "Wound Status:" preamble.
    body = text
    if "Wound Status:" in text:
        body = re.sub(r"^.*?Wound Status:\s*", "", text, flags=re.S)

    result = {
        "wound_type": None, "stage": None, "location": None,
        "length_cm": None, "width_cm": None, "depth_cm": None,
        "drainage": None, "source_format": "assessment",
        "low_confidence": True, "confidence_flags": [],
    }

    # Wound type + location: "<type> to <location> /"
    m = re.search(r"([A-Za-z][A-Za-z .'-]*?)\s+to\s+(.+?)\s*/", body, re.I)
    if m:
        result["wound_type"] = _map_assessment_wound_type(m.group(1))
        result["location"] = m.group(2).strip()

    # Measurements: "Measures L cm x W cm" with optional depth.
    m = re.search(
        r"Measures\s+([\d.]+)\s*cm?\s*x\s*([\d.]+)(?:\s*cm?\s*x\s*([\d.]+))?",
        body, re.I,
    )
    if m:
        result["length_cm"] = float(m.group(1))
        result["width_cm"] = float(m.group(2))
        if m.group(3):
            result["depth_cm"] = float(m.group(3))

    # Stage
    m = re.search(r"Stage:\s*(?:Stage\s*)?(\d+|N/A|Unstageable)", body, re.I)
    if m:
        raw_stage = m.group(1)
        if raw_stage.upper() == "N/A":
            result["stage"] = "unstageable"
            result["confidence_flags"].append(
                "stage listed as N/A — may be unstageable")
        elif raw_stage.lower() == "unstageable":
            result["stage"] = "unstageable"
        else:
            result["stage"] = raw_stage

    # Drainage: parse the "Drainage:" segment so type words are ignored.
    dm = re.search(r"Drainage:\s*(.+)", body, re.I)
    result["drainage"] = extract_drainage(dm.group(1) if dm else body)
    if not result["depth_cm"]:
        result["confidence_flags"].append("depth_cm not documented")

    return result if result["wound_type"] else None


def _parse_assessment_raw(raw):
    """Parse sectioned raw_json into a flat extraction result."""
    sections = {s.get("sectionName"): _questions_to_dict(s.get("questions", []))
                for s in raw.get("sections", [])}

    flags = []

    # Structured sections
    if "WOUND" in sections:
        w = sections["WOUND"]
        loc_sec = sections.get("LOCATION", {})
        drain_sec = sections.get("DRAINAGE", {})

        # Only prepend Laterality when Location doesn't already include a side.
        location_val = (loc_sec.get("Location") or "").strip()
        laterality = (loc_sec.get("Laterality") or "").strip()
        _has_side = re.match(r"^(left|right|bilateral)\b", location_val, re.I)
        if laterality and laterality.lower() not in ("n/a", "none", "bilateral") and not _has_side:
            location = f"{laterality} {location_val}".strip() if location_val else laterality
        else:
            location = location_val or None

        stage_raw = w.get("Stage")
        stage = _map_assessment_stage(stage_raw)
        if stage_raw and stage_raw.upper() == "N/A":
            flags.append("stage listed as N/A — may be unstageable")

        try:
            length_cm = float(w["Length (cm)"]) if w.get("Length (cm)") else None
        except (ValueError, TypeError):
            length_cm = None
        try:
            width_cm = float(w["Width (cm)"]) if w.get("Width (cm)") else None
        except (ValueError, TypeError):
            width_cm = None
        try:
            depth_cm = float(w["Depth (cm)"]) if w.get("Depth (cm)") else None
        except (ValueError, TypeError):
            depth_cm = None

        drainage = _map_assessment_drainage(drain_sec.get("Drainage Amount"))
        wound_type = _map_assessment_wound_type(w.get("Wound Type"))

        if not wound_type:
            return None

        return {
            "wound_type": wound_type,
            "stage": stage,
            "location": location,
            "length_cm": length_cm,
            "width_cm": width_cm,
            "depth_cm": depth_cm,
            "drainage": drainage,
            "source_format": "assessment",
            "low_confidence": False,
            "confidence_flags": flags,
        }

    # WOUND_INFO narrative text
    if "WOUND_INFO" in sections:
        narrative = sections["WOUND_INFO"].get("Wound narrative") or ""
        if not narrative:
            return None
        return _parse_wound_narrative(narrative)

    return None


# -- Extraction sources --


def extract_from_assessments(assessments):
    for assessment in assessments or []:
        if assessment.get("status") == "Complete" and assessment.get("is_current"):
            try:
                raw = json.loads(assessment.get("raw_json") or "{}")
            except (TypeError, json.JSONDecodeError):
                raw = {}
            result = _parse_assessment_raw(raw)
            if result is not None and result.get("wound_type"):
                return result
    return None


def extract_envive(text):
    result = {
        "wound_type": None, "stage": None, "location": None,
        "length_cm": None, "width_cm": None, "depth_cm": None,
        "drainage": None, "source_format": "envive_structured",
        "low_confidence": True, "confidence_flags": [],
    }

    m = re.search(r"Wound Status:\s*(.+?)\s+to\s+(.+?)\s*/", text, re.I)
    if m:
        result["wound_type"] = map_wound_type(m.group(1))
        result["location"] = m.group(2).strip()

    m = re.search(r"Measures\s+([\d.]+)\s*cm?\s*x\s*([\d.]+)\s*cm?", text, re.I)
    if m:
        result["length_cm"] = float(m.group(1))
        result["width_cm"] = float(m.group(2))

    m = re.search(r"Stage:\s*(?:Stage\s*)?(\d+|N/A|Unstageable)", text, re.I)
    if m:
        raw_stage = m.group(1)
        if raw_stage.upper() == "N/A":
            result["stage"] = "unstageable"
            result["confidence_flags"].append(
                "stage listed as N/A — may be unstageable")
        elif raw_stage.lower() == "unstageable":
            result["stage"] = "unstageable"
        else:
            result["stage"] = raw_stage

    # Depth not present in Envive notes.
    result["depth_cm"] = None
    result["confidence_flags"].append("depth_cm not documented")

    result["drainage"] = extract_drainage(text)
    return result


def _segment_depth(context):
    dm = re.search(r"depth\s*([\d.]+)", context, re.I)
    if dm:
        return float(dm.group(1))
    dm = re.search(r"([\d.]+)\s*cm\s+deep", context, re.I)
    if dm:
        return float(dm.group(1))
    return None


def _segment_stage(context):
    sm = re.search(r"stage\s*(\d+|unstageable)", context, re.I)
    if not sm:
        return None
    val = sm.group(1)
    return "unstageable" if val.lower() == "unstageable" else val


def extract_prose(text):
    if not text:
        return None

    # Strip approximation noise before matching.
    cleaned = re.sub(r"\b(aprx|approximately|approx|about)\b", "", text, flags=re.I)
    cleaned = cleaned.replace("~", "")

    meas_re = re.compile(r"([\d.]+)\s*x\s*([\d.]+)", re.I)
    wounds = []
    for m in meas_re.finditer(cleaned):
        length = float(m.group(1))
        width = float(m.group(2))
        pos = m.start()
        sentence_start = max(
            cleaned.rfind(".", 0, pos),
            cleaned.rfind("\n", 0, pos),
        ) + 1
        context = cleaned[sentence_start: m.end() + 120]
        wounds.append({
            "length_cm": length,
            "width_cm": width,
            "depth_cm": _segment_depth(context),
            "location": normalize_location(context),
            "wound_type": map_wound_type(context) or map_wound_type(cleaned),
            "stage": _segment_stage(context),
            "drainage": extract_drainage(context),
            "area": length * width,
        })

    if not wounds:
        return None

    def stage_num(w):
        try:
            return int(w["stage"])
        except (TypeError, ValueError):
            return -1

    primary = max(wounds, key=lambda w: (stage_num(w), w["area"]))
    flags = []

    if len(wounds) > 1:
        others = [w for w in wounds if w is not primary]
        other = max(others, key=lambda w: w["area"])
        stages = [stage_num(w) for w in wounds]
        selected_by_stage = (
            stage_num(primary) > -1 and stages.count(max(stages)) == 1
        )
        if selected_by_stage:
            flags.append("multi-wound note — primary selected by highest stage")
        else:
            flags.append(
                f"multi-wound note — primary selected by area "
                f"({primary['area']:.2f} cm\u00b2 vs {other['area']:.2f} cm\u00b2)"
            )

    result = {
        "wound_type": primary["wound_type"],
        "stage": primary["stage"],
        "location": primary["location"],
        "length_cm": primary["length_cm"],
        "width_cm": primary["width_cm"],
        "depth_cm": primary["depth_cm"],
        "drainage": primary["drainage"],
        "source_format": "prose",
        "low_confidence": True,
        "confidence_flags": flags,
    }
    if not primary["stage"]:
        flags.append("stage not documented")
    return result


_WOUND_KEYWORD_RE = re.compile(
    r"wound|ulcer|pressure|diabetic|venous|burn|abscess|lesion|skin breakdown",
    re.I,
)


def extract_llm(text):
    if not text or len(text) <= 50:
        return None
    if not _WOUND_KEYWORD_RE.search(text):
        return None

    prompt = f"""Extract wound care data from this clinical note.
Return ONLY valid JSON. Use null for any field not found.

Keys:
- wound_type: one of [pressure_ulcer, diabetic_foot_ulcer, venous_stasis_ulcer,
  arterial_ulcer, surgical_site_infection, abscess, burn] or null
- stage: "2"/"3"/"4"/"unstageable" or null
- location: body location string or null
- length_cm: float or null
- width_cm: float or null
- depth_cm: float or null
- drainage: one of [none, light, moderate, heavy] or null

Clinical note:
{text}

JSON only. No explanation. No markdown:"""

    try:
        import anthropic
        client = anthropic.Anthropic()
        msg = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=300,
            messages=[{"role": "user", "content": prompt}],
        )
        out = msg.content[0].text.strip()
        out = re.sub(r"^```json|^```|```$", "", out, flags=re.MULTILINE).strip()
    except Exception:
        return None

    try:
        data = json.loads(out)
    except (json.JSONDecodeError, TypeError):
        return {
            "error": "llm parse failed",
            "source_format": "llm",
            "low_confidence": True,
            "confidence_flags": ["llm extraction — verify all fields"],
        }

    return {
        "wound_type": data.get("wound_type"),
        "stage": str(data["stage"]) if data.get("stage") else None,
        "location": data.get("location"),
        "length_cm": float(data["length_cm"]) if data.get("length_cm") else None,
        "width_cm": float(data["width_cm"]) if data.get("width_cm") else None,
        "depth_cm": float(data["depth_cm"]) if data.get("depth_cm") else None,
        "drainage": data.get("drainage"),
        "source_format": "llm",
        "low_confidence": True,
        "confidence_flags": ["llm extraction — verify all fields"],
    }


# -- Confidence scoring --


def apply_confidence(result):
    if result is None or result.get("error"):
        return result
    low = False
    for field in ("wound_type", "location", "length_cm", "width_cm", "drainage"):
        if not result.get(field):
            low = True
    if not result.get("depth_cm"):
        low = True
    if result.get("confidence_flags"):
        low = True
    if result.get("source_format") == "llm":
        low = True
    result["low_confidence"] = low
    return result


# -- Extraction orchestration --


def extract_wound_data(bundle):
    assessments = bundle.get("assessments") or []
    notes = bundle.get("notes") or []

    result = extract_from_assessments(assessments)
    if result is not None:
        return apply_confidence(result)

    current_notes = [n for n in notes if n.get("is_current")]

    for target in ("envive_structured", "prose", "llm"):
        for note in current_notes:
            text = note.get("note_text") or ""
            if detect_format(text) != target:
                continue
            if target == "envive_structured":
                res = extract_envive(text)
            elif target == "prose":
                res = extract_prose(text)
            else:
                res = extract_llm(text)
            if res is None:
                continue
            if res.get("error"):
                return res
            if res.get("wound_type"):
                return apply_confidence(res)
    return None


# -- Routing --


def _is_wound_dx(d):
    code = d.get("icd10_code") or ""
    return any(code.startswith(p) for p in WOUND_PREFIXES)


def _parse_date(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)[:10]).date()
    except (ValueError, TypeError):
        return None


def _detect_duplicate(diagnoses, assessments, notes):
    # Signal 1: same ICD-10 code is both resolved AND active.
    wound_dx = [d for d in diagnoses if _is_wound_dx(d)]
    active = {d.get("icd10_code") for d in wound_dx
              if d.get("clinical_status") == "active"}
    resolved = {d.get("icd10_code") for d in wound_dx
                if d.get("clinical_status") == "resolved"}
    overlap = {c for c in (active & resolved) if c}
    if overlap:
        return (f"ICD-10 {sorted(overlap)[0]} previously resolved — "
                f"verify re-opening")

    # Signal 2: same wound location in 2+ Complete assessments within 7 days.
    complete = []
    for a in assessments or []:
        if a.get("status") != "Complete":
            continue
        try:
            raw = json.loads(a.get("raw_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            raw = {}
        # Location lives inside sections.
        secs = {s.get("sectionName"): _questions_to_dict(s.get("questions", []))
                for s in raw.get("sections", [])}
        loc = (secs.get("LOCATION", {}).get("Location")
               or secs.get("WOUND_INFO", {}).get("Wound narrative")
               or "").strip().lower()
        adate = _parse_date(a.get("assessment_date"))
        if loc and adate:
            complete.append((loc, adate))
    for i in range(len(complete)):
        for j in range(i + 1, len(complete)):
            if complete[i][0] == complete[j][0]:
                gap = abs((complete[i][1] - complete[j][1]).days)
                if gap <= 7:
                    return ("duplicate assessment — same location within 7 days")

    # Signal 3: 3+ identical note_type within 3 days.
    by_type = {}
    for n in notes or []:
        ntype = n.get("note_type")
        ndate = _parse_date(
            n.get("effective_date") or n.get("note_date") or n.get("created_at")
        )
        if ntype and ndate:
            by_type.setdefault(ntype, []).append(ndate)
    for ntype, dates in by_type.items():
        dates.sort()
        for i in range(len(dates) - 2):
            if (dates[i + 2] - dates[i]).days <= 3:
                return (f"3+ identical '{ntype}' notes within 3 days — "
                        f"possible duplicate")
    return None


def route(bundle, extraction):
    patient = bundle.get("patient") or {}
    diagnoses = bundle.get("diagnoses") or []
    coverage = bundle.get("coverage") or []
    notes = bundle.get("notes") or []
    assessments = bundle.get("assessments") or []

    # Gate 0 — duplicate claim detection
    dup = _detect_duplicate(diagnoses, assessments, notes)
    if dup:
        return "flag_for_review", dup

    # Gate 1 — payer
    if patient.get("primary_payer_code") != "MCB":
        return "reject", "Not Medicare Part B"

    # Gate 2 — coverage active
    today = date.today().isoformat()
    mcb_active = any(
        c.get("payer_code") == "MCB" and (
            c.get("effective_to") is None
            or str(c.get("effective_to", ""))[:10] >= today
        )
        for c in coverage
    )
    if not mcb_active:
        return "reject", "Medicare Part B coverage expired or inactive"

    # Gate 3 — active qualifying wound diagnosis
    has_wound = any(
        d.get("clinical_status") == "active" and _is_wound_dx(d)
        for d in diagnoses
    )
    if not has_wound:
        return "reject", "No active qualifying wound diagnosis"

    # Gate 4 — documentation exists
    if not notes and not assessments:
        return "reject", "No clinical notes or assessments found"

    # Gate 5 — extraction succeeded
    if extraction is None or extraction.get("error"):
        detail = extraction.get("error", "unknown") if extraction else "no data"
        return "reject", f"Extraction failed: {detail}"

    # Gate 6 — required fields present
    # stage is not required: abscesses, burns, venous ulcers don't have stages.
    required = ["wound_type", "location", "length_cm", "width_cm",
                "depth_cm", "drainage"]
    missing = [f for f in required if not extraction.get(f)]
    if missing:
        return "flag_for_review", f"Missing fields: {', '.join(missing)}"

    # Gate 7 — confidence
    if extraction.get("low_confidence") or extraction.get("source_format") == "llm":
        return "flag_for_review", "Narrative note — verify extracted values"

    # Pass
    return "auto_accept", "All required fields documented and verified"


# -- Row assembly --


def _patient_name(patient):
    name = patient.get("name")
    if name:
        return name
    parts = [patient.get("first_name"), patient.get("last_name")]
    joined = " ".join(p for p in parts if p)
    return joined or ""


def build_row(bundle, extraction, decision, reason):
    patient = bundle.get("patient") or {}
    ext = extraction or {}
    return {
        "patient_id": patient.get("patient_id"),
        "name": _patient_name(patient),
        "facility_id": patient.get("facility_id"),
        "payer": patient.get("primary_payer_code"),
        "decision": decision,
        "reason": reason,
        "wound_type": ext.get("wound_type"),
        "stage": ext.get("stage"),
        "location": ext.get("location"),
        "length_cm": ext.get("length_cm"),
        "width_cm": ext.get("width_cm"),
        "depth_cm": ext.get("depth_cm"),
        "drainage": ext.get("drainage"),
        "source_format": ext.get("source_format"),
        "confidence_flags": ext.get("confidence_flags"),
    }


# -- Main --


def main():
    bundles = load_all_patient_data()
    print(f"Loaded {len(bundles)} patient bundles from cache.")

    rows = []
    counts = {"auto_accept": 0, "flag_for_review": 0, "reject": 0}

    for bundle in bundles:
        extraction = extract_wound_data(bundle)
        decision, reason = route(bundle, extraction)
        counts[decision] = counts.get(decision, 0) + 1
        rows.append(build_row(bundle, extraction, decision, reason))

    os.makedirs(DATA_DIR, exist_ok=True)
    with open(RESULTS_PATH, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=2)

    print(f"\nWrote {RESULTS_PATH}")
    print(f"auto_accept:     {counts['auto_accept']}")
    print(f"flag_for_review: {counts['flag_for_review']}")
    print(f"reject:          {counts['reject']}")
    print(f"Total:           {len(rows)}")


if __name__ == "__main__":
    main()
