"""Live CMR availability checks for the distinct NASA IMERG V07 runs."""
from __future__ import annotations

from datetime import date

import requests

from nasa.cmr import BASE

RUNS = {
    "early": {"short_name": "GPM_3IMERGDE", "version": "07", "run": "Early",
        "latency": "about 4 hours", "status": "near-real-time, preliminary"},
    "late": {"short_name": "GPM_3IMERGDL", "version": "07", "run": "Late",
        "latency": "about 14 hours", "status": "near-real-time, preliminary"},
    "final": {"short_name": "GPM_3IMERGDF", "version": "07", "run": "Final",
        "latency": "about 3.5 months", "status": "post-real-time, gauge-adjusted research product"},
}


def _valid_range(start: str, end: str) -> None:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if last < first:
        raise ValueError("end must be on or after start")
    if (last - first).days > 366:
        raise ValueError("availability requests are limited to 367 days")


def run_availability(bbox: tuple[float, float, float, float], start: str, end: str,
        timeout: int = 45) -> dict:
    """Return live CMR collection and daily-granule coverage without downloading data."""
    _valid_range(start, end)
    west, south, east, north = map(float, bbox)
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ValueError("bbox must be west,south,east,north in geographic coordinates")
    runs = {}
    for key, product in RUNS.items():
        base = {"short_name": product["short_name"], "version": product["version"],
            "run": product["run"], "latency": product["latency"], "status": product["status"]}
        try:
            collection_response = requests.get(f"{BASE}/collections.json", params={
                "short_name": product["short_name"], "version": product["version"], "page_size": 1}, timeout=timeout)
            collection_response.raise_for_status()
            entries = collection_response.json().get("feed", {}).get("entry", [])
            if not entries:
                runs[key] = {**base, "data_status": "not_in_cmr", "granule_count": 0}
                continue
            collection = entries[0]
            granule_response = requests.get(f"{BASE}/granules.json", params={
                "short_name": product["short_name"], "version": product["version"],
                "bounding_box": f"{west},{south},{east},{north}",
                "temporal": f"{start}T00:00:00Z,{end}T23:59:59Z", "page_size": 2000}, timeout=timeout)
            granule_response.raise_for_status()
            granules = granule_response.json().get("feed", {}).get("entry", [])
            observed = sorted({item.get("time_start", "")[:10] for item in granules if item.get("time_start")})
            requested = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
            runs[key] = {**base, "data_status": "available" if observed else "unavailable",
                "collection_id": collection.get("id"), "collection_start": collection.get("time_start"),
                "collection_end": collection.get("time_end"), "granule_count": len(granules),
                "dates_with_granules": len(observed), "requested_dates": requested,
                "coverage_percentage": round(len(observed) / requested * 100, 2) if requested else 0,
                "first_granule_date": observed[0] if observed else None,
                "last_granule_date": observed[-1] if observed else None,
                "missing_dates": [d.isoformat() for d in _days(start, end) if d.isoformat() not in set(observed)],
                "source": "live NASA CMR metadata; no data granules downloaded"}
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            runs[key] = {**base, "data_status": "query_error", "error": f"{type(exc).__name__}: {exc}"}
    return {"bbox": [west, south, east, north], "start_date": start, "end_date": end,
        "runs": runs, "note": "Early, Late and Final are distinct products and are never substituted for one another."}


def _days(start: str, end: str):
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    for offset in range((last - first).days + 1):
        from datetime import timedelta
        yield first + timedelta(days=offset)
