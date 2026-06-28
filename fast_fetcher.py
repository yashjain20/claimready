"""
fast_fetcher.py — async fetch from the PointClickCare API, cached to data/.

Two patient identifiers:
    patient_id : string "FA-001"  used for /diagnoses, /coverage
    id         : integer 1        used for /notes, /assessments
"""

import asyncio
import json
import os
import sys

import aiohttp

BASE_URL = "https://hackathon.prod.pulsefoundry.ai"
DATA_DIR = "data"
FACILITY_IDS = [101, 102, 103]
MAX_CONCURRENT = 10
MAX_RETRIES = 6


# -- Disk cache --

def _cache_path(name: str) -> str:
    return os.path.join(DATA_DIR, f"{name}.json")


def _ensure_data_dir() -> None:
    os.makedirs(DATA_DIR, exist_ok=True)


def _cache_exists(name: str) -> bool:
    return os.path.exists(_cache_path(name))


def _load_cache(name: str):
    try:
        with open(_cache_path(name), "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None


def _save_cache(name: str, payload) -> None:
    _ensure_data_dir()
    with open(_cache_path(name), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)


# -- Fetch --

async def fetch_json(session, sem, path, params=None):
    """
    GET {BASE_URL}{path}.
    429 → exponential backoff via Retry-After, max 6 retries.
    422 → skip (return []).
    """
    async with sem:
        for attempt in range(MAX_RETRIES):
            try:
                async with session.get(BASE_URL + path, params=params) as resp:
                    if resp.status == 200:
                        return await resp.json()
                    if resp.status == 429:
                        retry_after = int(resp.headers.get("Retry-After", 3))
                        wait = retry_after * (2 ** attempt)
                        print(f"  429 on {path} {params or ''} — retry in {wait}s "
                              f"(attempt {attempt + 1}/{MAX_RETRIES})")
                        await asyncio.sleep(wait)
                        continue
                    if resp.status == 422:
                        print(f"  422 on {path} {params or ''} — skipping")
                        return []
                    print(f"  HTTP {resp.status} on {path} {params or ''} — "
                          f"retry (attempt {attempt + 1}/{MAX_RETRIES})")
                    await asyncio.sleep(2 ** attempt)
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                print(f"  network error on {path} {params or ''}: {exc} — "
                      f"retry (attempt {attempt + 1}/{MAX_RETRIES})")
                await asyncio.sleep(2 ** attempt)
        print(f"  giving up on {path} {params or ''} after {MAX_RETRIES} retries")
        return []


async def fetch_patients(session, sem, facility_id, since=None):
    name = f"patients_facility_{facility_id}"
    if _cache_exists(name):
        return _load_cache(name)
    params = {"facility_id": facility_id}
    if since:
        params["since"] = since
    data = await fetch_json(session, sem, "/pcc/patients", params)
    _save_cache(name, data)
    return data


async def fetch_detail(session, sem, endpoint, cache_name, params):
    if _cache_exists(cache_name):
        return _load_cache(cache_name)
    data = await fetch_json(session, sem, endpoint, params)
    _save_cache(cache_name, data)
    return data


async def fetch_patient_details(session, sem, patient, since=None):
    """Fetch diagnoses, coverage, notes, and assessments for one patient concurrently."""
    string_id = patient.get("patient_id")
    int_id = patient.get("id")

    notes_params = {"patient_id": int_id}
    assess_params = {"patient_id": int_id}
    if since:
        notes_params["since"] = since
        assess_params["since"] = since

    diagnoses, coverage, notes, assessments = await asyncio.gather(
        fetch_detail(session, sem, "/pcc/diagnoses",
                     f"diagnoses_{string_id}", {"patient_id": string_id}),
        fetch_detail(session, sem, "/pcc/coverage",
                     f"coverage_{string_id}", {"patient_id": string_id}),
        fetch_detail(session, sem, "/pcc/notes",
                     f"notes_{int_id}", notes_params),
        fetch_detail(session, sem, "/pcc/assessments",
                     f"assessments_{int_id}", assess_params),
    )
    return {
        "patient": patient,
        "diagnoses": diagnoses,
        "coverage": coverage,
        "notes": notes,
        "assessments": assessments,
    }


async def fetch_all(since=None):
    _ensure_data_dir()
    sem = asyncio.Semaphore(MAX_CONCURRENT)
    timeout = aiohttp.ClientTimeout(total=120)

    connector = aiohttp.TCPConnector(ssl=False)
    async with aiohttp.ClientSession(timeout=timeout, connector=connector) as session:
        health = await fetch_json(session, sem, "/health")
        print(f"Health: {health}")

        # 1. All patients across facilities
        all_patients = []
        for facility_id in FACILITY_IDS:
            patients = await fetch_patients(session, sem, facility_id, since)
            print(f"Facility {facility_id}: {len(patients)} patients")
            all_patients.extend(patients)

        _save_cache("all_patients", all_patients)
        print(f"Total patients: {len(all_patients)}")

        total_patients = len(all_patients)
        completed = 0

        async def fetch_one(patient):
            nonlocal completed
            bundle = await fetch_patient_details(session, sem, patient, since)
            completed += 1
            if completed % 20 == 0:
                print(f"  fetched details for {completed}/{total_patients} patients")
            return bundle

        results = await asyncio.gather(*[fetch_one(p) for p in all_patients])

        print(f"Done. Details cached for {len(results)} patients.")
        return list(results)


# -- Cache loader (no network) --


def load_all_patient_data():
    """Load all cached files and return a list of patient bundles."""
    all_patients = _load_cache("all_patients")
    if not all_patients:
        all_patients = []
        for facility_id in FACILITY_IDS:
            facility = _load_cache(f"patients_facility_{facility_id}")
            if facility:
                all_patients.extend(facility)

    bundles = []
    for patient in all_patients or []:
        string_id = patient.get("patient_id")
        int_id = patient.get("id")
        bundles.append({
            "patient": patient,
            "diagnoses": _load_cache(f"diagnoses_{string_id}") or [],
            "coverage": _load_cache(f"coverage_{string_id}") or [],
            "notes": _load_cache(f"notes_{int_id}") or [],
            "assessments": _load_cache(f"assessments_{int_id}") or [],
        })
    return bundles


# -- CLI --


def main():
    since = None
    if "--since" in sys.argv:
        i = sys.argv.index("--since")
        if i + 1 < len(sys.argv):
            since = sys.argv[i + 1]
            print(f"Incremental re-sync since: {since}")
    asyncio.run(fetch_all(since))


if __name__ == "__main__":
    main()
