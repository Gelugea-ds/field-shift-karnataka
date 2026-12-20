"""District MODIS NDVI composites and SMAP surface-soil-moisture summaries.

Original NASA granules are downloaded only after an explicit process request. GET
requests read processed summaries from the local cache and never start a job.
"""
from __future__ import annotations

import hashlib
import json
import logging
import errno
import os
import re
import socket
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

import numpy as np

from nasa.earthdata import authenticate, search_product
from nasa.cmr import search_granules

LOG = logging.getLogger("field_shift.satellite_indices")
PRODUCTS = {
    "modis": {"short_name": "MOD13Q1", "version": "061", "provider": "LPDAAC_ECS",
              "doi": "10.5067/MODIS/MOD13Q1.061", "frequency": "16-day composite",
              "spatial_resolution": "250 m", "variable": "NDVI", "units": "unitless"},
    "smap": {"short_name": "SPL3SMP_E", "version": "006", "provider": "NSIDC_ECS",
             "doi": "10.5067/M20OXIZHY3RJ", "frequency": "daily composite",
             "spatial_resolution": "9 km nominal", "variable": "surface soil moisture",
             "units": "m³/m³",
             "measurement_depth": "surface layer, approximately top 5 cm on average; effective depth varies with soil moisture conditions"},
}
DEFAULT_CACHE = Path(__file__).resolve().parents[1] / ".cache"
DOWNLOAD_WORKERS = 4
DOWNLOAD_MAX_ATTEMPTS = 4
DOWNLOAD_CONNECT_TIMEOUT_SECONDS = 20
DOWNLOAD_READ_TIMEOUT_SECONDS = 120
PROCESSOR_CACHE_VERSION = "satellite-indices-v5-smap-harmony-spatial-subset"
MODIS_PROCESSOR_CACHE_VERSION = "satellite-indices-v4-appeears-subset"
DEFAULT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE = 80.0
APPEEARS_API = "https://appeears.earthdatacloud.nasa.gov/api/"
APPEEARS_MODIS_LAYERS = {
    "NDVI": "_250m_16_days_NDVI",
    "DetailedQA": "_250m_16_days_VI_Quality",
    "SummaryQA": "_250m_16_days_pixel_reliability",
}
MODIS_PIXEL_SIZE_METERS = 231.65635826375
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def _safe_error(value) -> str:
    text = str(value)
    for secret in (os.getenv("EARTHDATA_TOKEN"), os.getenv("EARTHDATA_PASSWORD"),
            os.getenv("APPEEARS_PASSWORD")):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"https?://[^\s\"'<>?]+\?[^\s\"'<>]+",
        lambda match: match.group(0).split("?", 1)[0] + "?[REDACTED_QUERY]", text)
    return re.sub(r"(?i)(authorization|bearer|password|token)(\s*[:=]\s*|\s+)[^\s,;\"}]+",
        r"\1\2[REDACTED]", text)


def _key(kind: str, district: str, start: str, end: str) -> str:
    cache_revision = PROCESSOR_CACHE_VERSION if kind == "smap" else MODIS_PROCESSOR_CACHE_VERSION
    return hashlib.sha256(f"{kind}|{district.casefold()}|{start}|{end}|{cache_revision}".encode()).hexdigest()


def _root() -> Path:
    return Path(os.getenv("FIELD_SHIFT_CACHE_DIR") or DEFAULT_CACHE) / "satellite_indices"


def _summary_path(kind: str, district: str, start: str, end: str) -> Path:
    return _root() / "summaries" / kind / _key(kind, district, start, end) / "summary.json"


def _granule_dir(kind: str) -> Path:
    return _root() / "granules" / kind


def _validate_dates(start: str, end: str, max_days: int = 366) -> tuple[date, date]:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError) as exc:
        raise ValueError("Dates must use YYYY-MM-DD format.") from exc
    if last < first:
        raise ValueError("end_date must be on or after start_date.")
    if (last - first).days + 1 > max_days:
        raise ValueError(f"Requests are limited to {max_days} days.")
    return first, last


def _smap_minimum_coverage() -> float:
    value = float(os.getenv("FIELD_SHIFT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE",
        str(DEFAULT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE)))
    if not 0 <= value <= 100:
        raise ValueError("FIELD_SHIFT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE must be between 0 and 100.")
    return value


def _read_cached(kind: str, district: str, start: str, end: str):
    path = _summary_path(kind, district, start, end)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("observations"):
            metadata = PRODUCTS[kind]
            if result.get("data_status") != "unavailable":
                result["data_status"] = "cached"
            result["cache_status"] = "hit"
            result.setdefault("product", metadata["short_name"])
            result.setdefault("version", metadata["version"])
            result.setdefault("provider", metadata["provider"])
            result.setdefault("variable", metadata["variable"])
            result.setdefault("units", metadata["units"])
            result.setdefault("spatial_resolution", metadata["spatial_resolution"])
            result.setdefault("temporal_resolution", metadata["frequency"])
            if metadata.get("measurement_depth"):
                result.setdefault("measurement_depth", metadata["measurement_depth"])
            if not isinstance(result.get("provenance"), dict):
                result["provenance"] = {}
            result["provenance"].setdefault("product", metadata["short_name"])
            result["provenance"].setdefault("version", metadata["version"])
            result["provenance"].setdefault("provider", metadata["provider"])
            result["provenance"].setdefault("doi", metadata["doi"])
            return result
    except (OSError, ValueError, TypeError):
        pass
    return None


def load_summary(kind: str, district: str, start: str, end: str):
    if kind not in PRODUCTS:
        raise ValueError("Unsupported satellite product.")
    return _read_cached(kind, district, start, end) or unavailable(kind, district, start, end,
        f"No processed {PRODUCTS[kind]['short_name']} summary is cached for this district/date range. Use POST /satellite/{kind}/process to request NASA data processing.")


def unavailable(kind: str, district: str, start: str, end: str, reason: str):
    meta = PRODUCTS[kind]
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        expected = (_expected_modis_dates(first, last) if kind == "modis" else [
            (first + timedelta(days=offset)).isoformat()
            for offset in range((last-first).days+1)])
    except (TypeError, ValueError):
        expected = []
    if kind == "modis":
        observations = [{"date": day, "ndvi": None, "valid_pixel_count": 0,
            "district_pixel_count": None, "spatial_coverage_percentage": None}
            for day in expected]
    else:
        observations = [{"date": day, "soil_moisture_m3_m3": None,
            "am_mean_m3_m3": None, "pm_mean_m3_m3": None,
            "valid_pixel_count": 0, "district_pixel_count": None,
            "valid_observation_count": 0, "spatial_coverage_percentage": None}
            for day in expected]
    return {"data_status": "unavailable", "district": district, "start_date": start,
        "end_date": end, "product": meta["short_name"], "version": meta["version"],
        "provider": meta["provider"], "variable": meta["variable"], "units": meta["units"],
        "spatial_resolution": meta["spatial_resolution"], "temporal_resolution": meta["frequency"],
        "measurement_depth": meta.get("measurement_depth"),
        "observations": observations, "missing_observation_dates": expected,
        "valid_observation_count": 0, "requested_observation_count": len(expected),
        "coverage_percentage": 0, "unavailable_reason": reason, "data_status_reason": reason,
        "partial_success": False, "cache_status": "miss",
        "provenance": {"product": meta["short_name"], "version": meta["version"],
            "provider": meta["provider"], "doi": meta["doi"]}}


def processing_status(kind: str, district: str, start: str, end: str):
    key = _key(kind, district, start, end)
    with _lock:
        return dict(_jobs.get(key) or {"stage": "idle", "phase": "idle",
            "message": "No processing has been requested.", "granules_discovered": 0,
            "granules_required": 0, "granules_cached": 0, "granules_downloaded": 0,
            "files_downloaded": 0, "files_verified": 0,
            "granules_processed": 0, "granules_failed": 0, "failed_granules": [],
            "retry_count": 0, "retry_events": [], "dates_with_granules": 0,
            "dates_processed": 0, "dates_required": 0})


def queue_processing(kind: str, district: str, start: str, end: str) -> bool:
    key = _key(kind, district, start, end)
    with _lock:
        if _jobs.get(key, {}).get("stage") in {"queued", "discovering", "downloading", "processing"}:
            return False
        _jobs[key] = {"stage": "queued", "phase": "queued", "message": "Processing request queued.",
            "granules_discovered": 0, "granules_required": 0, "granules_cached": 0,
            "files_downloaded": 0, "files_verified": 0,
            "granules_downloaded": 0, "granules_processed": 0, "granules_failed": 0,
            "failed_granules": [], "retry_count": 0, "retry_events": [],
            "dates_with_granules": 0, "dates_processed": 0, "dates_required": 0,
            "updated_at_utc": datetime.now(timezone.utc).isoformat()}
        return True


def _progress(kind: str, district: str, start: str, end: str, **fields):
    key = _key(kind, district, start, end)
    with _lock:
        _jobs[key] = {**_jobs.get(key, {}), **fields,
            "updated_at_utc": datetime.now(timezone.utc).isoformat()}


def _granule_day(kind: str, path: Path):
    path = Path(path)
    if kind == "modis":
        match = re.search(r"\.A(\d{4})(\d{3})\.", path.name)
        if match:
            return date(int(match.group(1)), 1, 1).fromordinal(
                date(int(match.group(1)), 1, 1).toordinal() + int(match.group(2)) - 1).isoformat()
    else:
        match = re.search(r"(?:SMAP_L3_SM_P_E_|SPL3SMP_E\.)(\d{8})", path.name)
        if match:
            return datetime.strptime(match.group(1), "%Y%m%d").date().isoformat()
    return None


def _expected_modis_dates(first: date, last: date):
    dates = []
    for year in range(first.year, last.year + 1):
        cursor = date(year, 1, 1)
        while cursor <= date(year, 12, 31):
            composite_end = min(cursor + timedelta(days=15), date(year, 12, 31))
            if cursor <= last and composite_end >= first:
                dates.append(cursor.isoformat())
            cursor += timedelta(days=16)
    return dates


def _granule_matches_range(kind: str, granule_day: str, first: date, last: date) -> bool:
    day = date.fromisoformat(granule_day)
    if kind == "modis":
        composite_end = min(day + timedelta(days=15), date(day.year, 12, 31))
        return day <= last and composite_end >= first
    return first <= day <= last


class _GranuleHTTPError(RuntimeError):
    def __init__(self, status_code: int):
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}")


def _verified_granule(kind: str, path: Path) -> bool:
    """Check that a cache entry is a complete product file before reusing it."""
    if not path.is_file() or path.stat().st_size <= 1024:
        return False
    if kind == "smap":
        try:
            import h5py
            with h5py.File(path, "r") as source:
                for suffix, group_name in (("am", "Soil_Moisture_Retrieval_Data_AM"),
                                           ("pm", "Soil_Moisture_Retrieval_Data_PM")):
                    if group_name not in source:
                        continue
                    group = source[group_name]
                    moisture_names = ("soil_moisture", f"soil_moisture_{suffix}",
                        f"soil_moisture_dca_{suffix}", "soil_moisture_dca")
                    quality_names = ("retrieval_qual_flag", f"retrieval_qual_flag_{suffix}",
                        f"retrieval_qual_flag_dca_{suffix}", "retrieval_qual_flag_dca")
                    lat_names = ("latitude", f"latitude_{suffix}")
                    lon_names = ("longitude", f"longitude_{suffix}")
                    moisture = next((group[name] for name in moisture_names if name in group), None)
                    quality = next((group[name] for name in quality_names if name in group), None)
                    latitude = next((group[name] for name in lat_names if name in group), None)
                    longitude = next((group[name] for name in lon_names if name in group), None)
                    if (moisture is not None and quality is not None and latitude is not None
                            and longitude is not None and len(moisture.shape) == 2
                            and moisture.shape == quality.shape == latitude.shape == longitude.shape):
                        return True
            return False
        except (OSError, ValueError, ImportError):
            return False

    # HDF4 MOD13Q1 granules carry this signature. Opening the raster subdatasets
    # is deferred to processing, which also checks that NDVI and QA grids align.
    try:
        with path.open("rb") as source:
            signature = source.read(4)
        return signature == b"\x0e\x03\x13\x01"
    except OSError:
        return False


def _required_data_links(kind: str, granule):
    extension = ".hdf" if kind == "modis" else ".h5"
    try:
        links = granule.data_links()
    except (AttributeError, TypeError):
        return []
    return [link for link in links if Path(urlsplit(link).path).suffix.casefold() == extension]


def _appeears_output_dir(district: str, days: list[str], geometry) -> Path:
    signature = f"{MODIS_PROCESSOR_CACHE_VERSION}|{district.casefold()}|{','.join(days)}|{_geometry_digest(geometry)}"
    key = hashlib.sha256(signature.encode()).hexdigest()
    return _root() / "subsets" / "modis" / key


def _appeears_dates(days: list[str]):
    return [{"startDate": date.fromisoformat(day).strftime("%m-%d-%Y"),
             "endDate": date.fromisoformat(day).strftime("%m-%d-%Y")} for day in days]


def _appeears_filename_day(filename: str):
    match = re.search(r"_doy(\d{4})(\d{3})", filename, re.IGNORECASE)
    if not match:
        return None
    year, doy = int(match.group(1)), int(match.group(2))
    try:
        return date(year, 1, 1).fromordinal(date(year, 1, 1).toordinal() + doy - 1).isoformat()
    except ValueError:
        return None


def _appeears_layer_from_filename(filename: str):
    name = Path(filename).name.casefold()
    for key, layer in APPEEARS_MODIS_LAYERS.items():
        if layer.casefold() in name:
            return key
    return None


def _validate_appeears_modis_rasters(layer_sets: dict[str, dict[str, Path]]):
    """Reject incomplete or non-native/misaligned AppEEARS data before processing."""
    import rasterio

    expected_layers = set(APPEEARS_MODIS_LAYERS)
    for day, paths in layer_sets.items():
        if set(paths) != expected_layers:
            raise ValueError(f"AppEEARS date {day} is missing a required MODIS layer.")
        datasets = {key: rasterio.open(path) for key, path in paths.items()}
        try:
            ndvi = datasets["NDVI"]
            if not ndvi.crs or "SINUSOIDAL" not in ndvi.crs.to_wkt().upper():
                raise ValueError("AppEEARS MODIS output CRS is not native MODIS sinusoidal.")
            if abs(ndvi.transform.a - MODIS_PIXEL_SIZE_METERS) > 0.01 or abs(ndvi.transform.e + MODIS_PIXEL_SIZE_METERS) > 0.01:
                raise ValueError("AppEEARS MODIS output resolution is not the native 250 m grid.")
            if abs(ndvi.transform.b) > 1e-9 or abs(ndvi.transform.d) > 1e-9:
                raise ValueError("AppEEARS MODIS output grid is rotated and cannot be aligned safely.")
            # MODIS sinusoidal global grid origin; native subsets must begin on
            # the same 250 m pixel lattice as the source HDF tiles.
            col_position = (ndvi.transform.c - (-20015109.354)) / MODIS_PIXEL_SIZE_METERS
            row_position = (10007554.677 - ndvi.transform.f) / MODIS_PIXEL_SIZE_METERS
            if abs(col_position - round(col_position)) > 0.01 or abs(row_position - round(row_position)) > 0.01:
                raise ValueError("AppEEARS MODIS output origin is not aligned to the native pixel lattice.")
            for key, ds in datasets.items():
                if ds.width <= 0 or ds.height <= 0:
                    raise ValueError(f"AppEEARS returned an empty {key} raster.")
                if (ds.width != ndvi.width or ds.height != ndvi.height or ds.crs != ndvi.crs
                        or not np.allclose(tuple(ds.transform), tuple(ndvi.transform), rtol=0, atol=1e-6)):
                    raise ValueError("AppEEARS MODIS layers do not share one aligned native grid.")
                if ds.count != 1:
                    raise ValueError(f"AppEEARS returned an unexpected band count for {key}.")
                expected_fill = {"NDVI": -3000, "DetailedQA": 65535, "SummaryQA": -1}[key]
                if ds.nodata is None or int(ds.nodata) != expected_fill:
                    raise ValueError(f"AppEEARS {key} fill value does not match MOD13Q1 V061.")
                if key == "NDVI" and np.dtype(ds.dtypes[0]) != np.dtype("int16"):
                    raise ValueError("AppEEARS NDVI is not in the validated native int16 raw-value form.")
                if key == "DetailedQA" and np.dtype(ds.dtypes[0]) != np.dtype("uint16"):
                    raise ValueError("AppEEARS DetailedQA is not in the validated uint16 form.")
                values = ds.read(1)
                if key == "NDVI" and np.any((values != expected_fill) & ((values < -2000) | (values > 10000))):
                    raise ValueError("AppEEARS NDVI contains values outside the product valid range.")
                if key == "SummaryQA" and np.any((values != expected_fill) & ((values < 0) | (values > 3))):
                    raise ValueError("AppEEARS pixel reliability contains values outside the product valid range.")
        finally:
            for ds in datasets.values():
                ds.close()
    return True


def _appeears_modis_subset(district: str, days: list[str], geometry, progress_callback=None):
    """Fetch exactly the requested MOD13Q1 dates, area and QA layers.

    Returns date keyed raster paths and non-secret retrieval metadata. Raises on
    any authentication, transport, task, layer, or native-grid validation error
    so the caller can use the established full-tile CMR fallback.
    """
    import requests
    from shapely.geometry import mapping

    if not days:
        raise ValueError("No MODIS composite dates were requested.")
    started = time.monotonic()
    output_dir = _appeears_output_dir(district, days, geometry)
    output_dir.mkdir(parents=True, exist_ok=True)
    expected = set(days)
    expected_keys = set(APPEEARS_MODIS_LAYERS)
    cached_sets = {}
    for path in output_dir.rglob("*.tif"):
        day, layer = _appeears_filename_day(path.name), _appeears_layer_from_filename(path.name)
        if day in expected and layer in expected_keys and path.is_file() and path.stat().st_size > 1024:
            cached_sets.setdefault(path.parent, {}).setdefault(day, {})[layer] = path
    for present in cached_sets.values():
        if set(present) != expected or any(set(layers) != expected_keys for layers in present.values()):
            continue
        try:
            _validate_appeears_modis_rasters(present)
            return present, {"method": "appeears_subset_cache", "source": "AppEEARS MOD13Q1.061",
                "payload_bytes": 0, "layers": list(APPEEARS_MODIS_LAYERS.values()), "dates": days,
                "files_downloaded": 0, "processing_seconds": round(time.monotonic() - started, 3)}
        except Exception:
            # Existing files are retained; invalid cached subsets are ignored.
            continue

    username = os.getenv("APPEEARS_USERNAME") or os.getenv("EARTHDATA_USERNAME")
    password = os.getenv("APPEEARS_PASSWORD") or os.getenv("EARTHDATA_PASSWORD")
    if not username or not password:
        raise RuntimeError("AppEEARS credentials are not configured.")

    payload_bytes = 0
    session = requests.Session()
    timeout = (20, 120)
    login = session.post(APPEEARS_API + "login", auth=(username, password),
        data={"grant_type": "client_credentials"}, timeout=timeout)
    login.raise_for_status()
    token = login.json().get("token")
    if not token:
        raise RuntimeError("AppEEARS authentication returned no access token.")
    headers = {"Authorization": f"Bearer {token}"}
    del token
    layer_response = session.get(APPEEARS_API + "product/MOD13Q1.061", timeout=timeout)
    layer_response.raise_for_status()
    layer_metadata = layer_response.json()
    for layer in APPEEARS_MODIS_LAYERS.values():
        if layer not in layer_metadata or not layer_metadata[layer].get("Available"):
            raise ValueError(f"Required AppEEARS MOD13Q1 layer is unavailable: {layer}.")
    projection_response = session.get(APPEEARS_API + "spatial/proj", timeout=timeout)
    projection_response.raise_for_status()
    projections = projection_response.json()
    if not any(item.get("Name") == "native" and item.get("Available") for item in projections):
        raise ValueError("AppEEARS native output projection is unavailable.")
    geojson_geometry = mapping(geometry) if hasattr(geometry, "geom_type") else geometry
    feature = {"type": "Feature", "properties": {}, "geometry": geojson_geometry}
    task = {"task_name": f"FieldShift_MOD13Q1_{_slug(district)}_{days[0]}_{days[-1]}",
        "task_type": "area", "params": {"dates": _appeears_dates(days),
        "layers": [{"product": "MOD13Q1.061", "layer": layer}
            for layer in APPEEARS_MODIS_LAYERS.values()],
        "output": {"projection": "native", "format": {"type": "geotiff"}},
        "geo": {"type": "FeatureCollection", "features": [feature]}}}
    # A prior request may still be running after the local worker or HTTP
    # request timed out. Resume its AppEEARS task instead of submitting a
    # duplicate statewide-sized subset.
    task_id = None
    task_dir = None
    for candidate in sorted(output_dir.iterdir()):
        if not candidate.is_dir() or not re.fullmatch(r"[0-9a-fA-F-]{36}", candidate.name):
            continue
        try:
            probe = session.get(APPEEARS_API + f"task/{candidate.name}", headers=headers, timeout=timeout)
            probe.raise_for_status()
            state = str(probe.json().get("status", "")).casefold()
            if state not in {"error", "failed", "expired", "cancelled"}:
                task_id, task_dir = candidate.name, candidate
                break
        except Exception:
            continue
    if task_id is None:
        task_response = session.post(APPEEARS_API + "task", json=task, headers=headers, timeout=timeout)
        task_response.raise_for_status()
        body = task_response.json()
        task_id = body.get("task_id") or body.get("taskid") or body.get("id")
        if not task_id:
            raise RuntimeError("AppEEARS did not return a task identifier.")
        task_dir = output_dir / re.sub(r"[^A-Za-z0-9_-]", "_", str(task_id))
        task_dir.mkdir(parents=True, exist_ok=False)
    deadline = time.monotonic() + 1800
    while True:
        status_response = session.get(APPEEARS_API + f"task/{task_id}", headers=headers, timeout=timeout)
        status_response.raise_for_status()
        state = str(status_response.json().get("status", "")).casefold()
        if state in {"done", "complete", "completed"}:
            break
        if state in {"error", "failed", "expired", "cancelled"}:
            raise RuntimeError(f"AppEEARS subset task ended with status {state}.")
        if time.monotonic() >= deadline:
            raise TimeoutError("AppEEARS subset task timed out.")
        time.sleep(15)
    bundle_response = session.get(APPEEARS_API + f"bundle/{task_id}", headers=headers, timeout=timeout)
    bundle_response.raise_for_status()
    files = bundle_response.json().get("files", [])
    layer_sets = {}
    for item in files:
        filename = Path(item.get("file_name", "")).name
        layer, day = _appeears_layer_from_filename(filename), _appeears_filename_day(filename)
        file_id = item.get("file_id")
        if layer not in expected_keys or day not in expected or file_id is None:
            continue
        response = session.get(APPEEARS_API + f"bundle/{task_id}/{file_id}",
            headers=headers, stream=True, timeout=timeout)
        response.raise_for_status()
        destination = task_dir / filename
        byte_count = 0
        with destination.open("wb") as target:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    target.write(chunk)
                    byte_count += len(chunk)
        payload_bytes += byte_count
        layer_sets.setdefault(day, {})[layer] = destination
        if progress_callback:
            progress_callback(payload_bytes, sum(len(value) for value in layer_sets.values()),
                round(time.monotonic() - started, 3))
    if set(layer_sets) != expected or any(set(layers) != expected_keys for layers in layer_sets.values()):
        missing = sorted(day for day in expected if day not in layer_sets or set(layer_sets[day]) != expected_keys)
        raise ValueError(f"AppEEARS response omitted required MODIS layers for dates: {', '.join(missing)}.")
    _validate_appeears_modis_rasters(layer_sets)
    return layer_sets, {"method": "appeears_area_subset", "source": "AppEEARS MOD13Q1.061",
        "task_id": task_id, "payload_bytes": payload_bytes,
        "files_downloaded": sum(len(layers) for layers in layer_sets.values()),
        "layers": list(APPEEARS_MODIS_LAYERS.values()), "dates": days,
        "processing_seconds": round(time.monotonic() - started, 3)}


def _is_retryable_download_error(exc: Exception) -> bool:
    import requests
    if isinstance(exc, _GranuleHTTPError):
        return exc.status_code in {408, 425, 429, 500, 502, 503, 504}
    current = exc
    while current is not None:
        if isinstance(current, (requests.exceptions.Timeout, requests.exceptions.ConnectionError,
                socket.gaierror, TimeoutError)):
            return True
        current = current.__cause__ or current.__context__
    message = str(exc).casefold()
    return any(token in message for token in ("name resolution", "temporary failure in name",
        "connection reset", "connection refused", "timed out", "temporary dns"))


def _download_error_text(exc: Exception) -> str:
    if isinstance(exc, _GranuleHTTPError):
        if exc.status_code in {401, 403}:
            return f"Earthdata authorization was rejected (HTTP {exc.status_code}). Verify backend credentials and product access."
        return f"NASA download returned HTTP {exc.status_code}."
    if _is_retryable_download_error(exc):
        return "Temporary DNS or connection failure."
    if isinstance(exc, OSError):
        if getattr(exc, "errno", None) == errno.ENOSPC:
            return f"Insufficient disk space while writing granule ({_safe_error(exc)}). Free space or move FIELD_SHIFT_CACHE_DIR to a larger drive, then retry."
        return f"Download filesystem error ({type(exc).__name__}: {_safe_error(exc)})."
    return f"Download failed ({type(exc).__name__})."


def _log_download_exception(filename: str, attempt: int, exc: Exception):
    formatted = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    LOG.error("NASA granule download failed for %s on attempt %d: %s: %s\n%s",
        filename, attempt, type(exc).__name__, _safe_error(exc), _safe_error(formatted))


def _download_data_link(kind: str, link: str, root: Path, auth, retry_callback=None) -> Path:
    import requests
    filename = Path(urlsplit(link).path).name
    if not filename:
        raise ValueError("NASA granule link has no filename.")
    target = root / filename
    if _verified_granule(kind, target):
        return target
    partial = root / f".{filename}.part"
    restart_from_zero = False
    for attempt in range(1, DOWNLOAD_MAX_ATTEMPTS + 1):
        offset = partial.stat().st_size if partial.is_file() and not restart_from_zero else 0
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        try:
            session = auth.get_session()
            with session.get(link, headers=headers, stream=True, allow_redirects=True,
                    timeout=(DOWNLOAD_CONNECT_TIMEOUT_SECONDS, DOWNLOAD_READ_TIMEOUT_SECONDS)) as response:
                if response.status_code >= 400:
                    if response.status_code == 416 and offset:
                        restart_from_zero = True
                        raise ValueError("NASA rejected the saved partial-file range; restarting the granule download.")
                    raise _GranuleHTTPError(response.status_code)
                if offset and response.status_code == 206:
                    content_range = response.headers.get("Content-Range", "")
                    if content_range and not content_range.startswith(f"bytes {offset}-"):
                        raise ValueError("Server returned an invalid byte range for the partial granule.")
                    mode = "ab"
                else:
                    mode = "wb"
                    offset = 0
                with partial.open(mode) as output:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            output.write(chunk)
            if not _verified_granule(kind, partial):
                restart_from_zero = True
                raise ValueError("Downloaded file failed product-format verification.")
            os.replace(partial, target)
            return target
        except Exception as exc:
            retryable = _is_retryable_download_error(exc) or isinstance(exc, ValueError)
            if not retryable or attempt >= DOWNLOAD_MAX_ATTEMPTS:
                _log_download_exception(filename, attempt, exc)
                raise RuntimeError(_download_error_text(exc)) from exc
            restart_from_zero = restart_from_zero or isinstance(exc, ValueError)
            delay = min(2 ** (attempt - 1), 8)
            if retry_callback:
                retry_callback(attempt, delay, _download_error_text(exc))
            time.sleep(delay)
    raise RuntimeError("NASA granule download exhausted its retry attempts.")


def _download_granule(kind: str, granule, links: list[str], root: Path, auth, on_retry=None):
    downloaded = []
    for link in links:
        name = Path(urlsplit(link).path).name
        callback = (lambda attempt, delay, reason, filename=name:
            on_retry(filename, attempt, delay, reason)) if on_retry else None
        downloaded.append(_download_data_link(kind, link, root, auth, callback))
    return downloaded


def _geometry_digest(geometry) -> str:
    value = geometry.wkb if hasattr(geometry, "wkb") else json.dumps(geometry, sort_keys=True).encode()
    return hashlib.sha256(value).hexdigest()


def _granule_checkpoint_path(kind: str, district: str, granule: Path, geometry) -> Path:
    stat = granule.stat()
    processor_version = PROCESSOR_CACHE_VERSION if kind == "smap" else MODIS_PROCESSOR_CACHE_VERSION
    signature = f"{processor_version}|{kind}|{district.casefold()}|{_geometry_digest(geometry)}|{granule.name}|{stat.st_size}|{stat.st_mtime_ns}"
    key = hashlib.sha256(signature.encode()).hexdigest()
    return _root() / "checkpoints" / kind / _slug(district) / f"{key}.json"


def _read_granule_checkpoint(kind: str, district: str, granule: Path, geometry):
    path = _granule_checkpoint_path(kind, district, granule, geometry)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return payload.get("stats") if isinstance(payload.get("stats"), dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _write_granule_checkpoint(kind: str, district: str, granule: Path, geometry, stats: dict):
    path = _granule_checkpoint_path(kind, district, granule, geometry)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({"granule": granule.name, "stats": stats}, allow_nan=False),
        encoding="utf-8")
    os.replace(temporary, path)


def _discover_and_download(kind: str, district: str, first: date, last: date, geometry):
    root = _granule_dir(kind)
    root.mkdir(parents=True, exist_ok=True)
    extension = ".hdf" if kind == "modis" else ".h5"
    local = [path for path in root.iterdir() if path.is_file() and path.suffix.casefold() == extension
             and (day := _granule_day(kind, path)) and _granule_matches_range(kind, day, first, last)
             and _verified_granule(kind, path)]
    meta = PRODUCTS[kind]
    has_credentials = bool(os.getenv("EARTHDATA_TOKEN") or
        (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")))
    if not has_credentials:
        unique_local = list(dict.fromkeys(local))
        expected_dates = (_expected_modis_dates(first, last) if kind == "modis" else [
            (first + timedelta(days=offset)).isoformat() for offset in range((last-first).days + 1)])
        _progress(kind, district, first.isoformat(), last.isoformat(), stage="discovering",
            phase="discovery_complete", message=(f"Using {len(unique_local)} verified cached granules; "
            "Earthdata credentials are unavailable for discovering additional data."),
            granules_discovered=len(unique_local), granules_required=len(unique_local),
            granules_cached=len(unique_local), files_verified=len(unique_local), files_downloaded=0,
            granules_downloaded=0, granules_processed=0,
            granules_failed=0, failed_granules=[], dates_with_granules=len({
                _granule_day(kind, path) for path in unique_local}), dates_required=len(expected_dates))
        return unique_local, "cached" if local else "unavailable", 0, len(unique_local)
    auth = authenticate()
    minx, miny, maxx, maxy = geometry.bounds
    granules = search_product(meta["short_name"], meta["version"],
        (minx, miny, maxx, maxy), (first.isoformat(), last.isoformat()), count=2000)
    if not granules:
        unique_local = list(dict.fromkeys(local))
        expected_dates = (_expected_modis_dates(first, last) if kind == "modis" else [
            (first + timedelta(days=offset)).isoformat() for offset in range((last-first).days + 1)])
        _progress(kind, district, first.isoformat(), last.isoformat(), stage="discovering",
            phase="discovery_complete", message=f"NASA discovery returned no granules; "
            f"using {len(unique_local)} verified cached granules.",
            granules_discovered=0, granules_required=0, granules_cached=len(unique_local),
            files_verified=len(unique_local), files_downloaded=0,
            granules_downloaded=0, granules_processed=0, granules_failed=0, failed_granules=[],
            dates_with_granules=len({_granule_day(kind, path) for path in unique_local}),
            dates_required=len(expected_dates))
        return unique_local, "cached" if local else "live", 0, 0
    existing_names = {path.name for path in local}
    required = []
    failed_granules = []
    for granule in granules:
        links = _required_data_links(kind, granule)
        names = [Path(urlsplit(link).path).name for link in links]
        granule_days = [day for name in names if (day := _granule_day(kind, Path(name)))
            and _granule_matches_range(kind, day, first, last)]
        links = [link for link in links if (day := _granule_day(kind, Path(urlsplit(link).path).name))
            and _granule_matches_range(kind, day, first, last)]
        if not links:
            failed_granules.append({"granule": names[0] if names else "unknown", "error": "No product data file link was returned."})
            continue
        required.append({"granule": granule, "day": granule_days[0] if granule_days else None,
            "links": links, "cached": all(name in existing_names for name in names)})

    cached_count = sum(1 for item in required if item["cached"])
    cached_file_count = sum(len(item["links"]) for item in required if item["cached"])
    pending = [item for item in required if not item["cached"]]
    expected_dates = (_expected_modis_dates(first, last) if kind == "modis" else [
        (first + timedelta(days=offset)).isoformat() for offset in range((last-first).days + 1)])
    dates_with_granules = len({item["day"] for item in required if item["day"]})
    key_dates = {"start": first.isoformat(), "end": last.isoformat()}
    _progress(kind, district, first.isoformat(), last.isoformat(), stage="downloading",
        message=f"Found {len(required)} granules: {cached_count} verified in cache; downloading {len(pending)}.",
        phase="downloading", granules_discovered=len(granules), granules_required=len(required),
        granules_cached=cached_count, files_verified=cached_file_count, files_downloaded=0,
        granules_downloaded=0, granules_processed=0,
        granules_failed=len(failed_granules), failed_granules=failed_granules,
        retrying_granule=None, retry_count=0, dates_with_granules=dates_with_granules,
        dates_processed=0, dates_required=len(expected_dates))
    downloaded_count = 0
    downloaded_file_count = 0
    downloaded_bytes = 0
    retry_events = []
    progress_lock = threading.Lock()

    # Avoid starting dozens of large HDF5 transfers when the cache volume cannot
    # hold them. Use existing granule sizes and account for resumable .part files.
    if pending and local:
        typical_size = int(np.median([path.stat().st_size for path in local]))
        estimated_remaining = 0
        for item in pending:
            for link in item["links"]:
                filename = Path(urlsplit(link).path).name
                partial = root / f".{filename}.part"
                partial_size = partial.stat().st_size if partial.is_file() else 0
                estimated_remaining += max(0, typical_size - partial_size)
        free_bytes = shutil.disk_usage(root).free
        reserve_bytes = max(128 * 1024 * 1024, typical_size // 10)
        if free_bytes < estimated_remaining + reserve_bytes:
            message = (f"Insufficient cache disk space: {free_bytes:,} bytes free; "
                f"about {estimated_remaining:,} bytes plus {reserve_bytes:,} bytes reserve are needed "
                f"for {len(pending)} remaining granules. Existing verified granules were kept.")
            LOG.error("NASA download preflight stopped: %s", message)
            failed_granules.extend({"granule": Path(urlsplit(link).path).name, "error": message}
                for item in pending for link in item["links"])
            pending = []

    def retry_update(filename, attempt, delay, reason):
        event = {"granule": filename, "attempt": attempt, "retry_in_seconds": delay, "reason": reason}
        with progress_lock:
            retry_events.append(event)
            recent = retry_events[-10:]
            retry_total = len(retry_events)
        _progress(kind, district, key_dates["start"], key_dates["end"], stage="downloading",
            phase="retrying", message=f"Retry {attempt}/{DOWNLOAD_MAX_ATTEMPTS} for {filename} after {reason}",
            retrying_granule=event, retry_count=retry_total, retry_events=recent)

    if pending:
        with ThreadPoolExecutor(max_workers=min(DOWNLOAD_WORKERS, len(pending)),
                thread_name_prefix="satellite-download") as executor:
            futures = {executor.submit(_download_granule, kind, item["granule"], item["links"],
                root, auth, retry_update): item for item in pending}
            for done, future in enumerate(as_completed(futures), start=1):
                item = futures[future]
                label = Path(urlsplit(item["links"][0]).path).name
                try:
                    completed_paths = future.result()
                    downloaded_count += 1
                    downloaded_file_count += len(item["links"])
                    if kind == "modis":
                        downloaded_bytes += sum(path.stat().st_size for path in completed_paths if path.is_file())
                except Exception as exc:
                    failed_granules.append({"granule": label, "error": _safe_error(exc)})
                    LOG.error("NASA granule job failed for %s: %s: %s", label,
                        type(exc).__name__, _safe_error(exc))
                _progress(kind, district, first.isoformat(), last.isoformat(), stage="downloading",
                    phase="downloading", message=f"Downloads finished: {downloaded_count}/{len(pending)} new; "
                    f"{cached_count} verified in cache; {len(failed_granules)} failed.",
                    granules_discovered=len(granules), granules_required=len(required),
                    granules_cached=cached_count, granules_downloaded=downloaded_count,
                    files_downloaded=downloaded_file_count,
                    **({"payload_bytes": downloaded_bytes} if kind == "modis" else {}),
                    files_verified=cached_file_count + downloaded_file_count,
                    granules_failed=len(failed_granules), failed_granules=failed_granules,
                    retry_count=len(retry_events), retry_events=retry_events[-10:],
                    dates_with_granules=dates_with_granules, dates_required=len(expected_dates))

    relevant = [path for path in root.iterdir() if path.is_file() and path.suffix.casefold() == extension
        and (day := _granule_day(kind, path)) and _granule_matches_range(kind, day, first, last)
        and _verified_granule(kind, path)]
    source_status = "mixed_live_cached" if cached_count and downloaded_count else "cached" if cached_count else "live"
    _progress(kind, district, first.isoformat(), last.isoformat(), stage="downloading",
        phase="download_complete", message=f"Download stage finished: {cached_count} cached, "
        f"{downloaded_count} downloaded, {len(failed_granules)} failed.",
        granules_discovered=len(granules), granules_required=len(required),
        granules_cached=cached_count, granules_downloaded=downloaded_count,
        files_downloaded=downloaded_file_count,
        **({"payload_bytes": downloaded_bytes} if kind == "modis" else {}),
        files_verified=cached_file_count + downloaded_file_count,
        granules_failed=len(failed_granules), failed_granules=failed_granules,
        retry_count=len(retry_events), retry_events=retry_events[-10:],
        dates_with_granules=dates_with_granules, dates_required=len(expected_dates))
    return relevant, source_status if relevant else ("unavailable" if not has_credentials else source_status), downloaded_count, len(granules)


def _discover_and_subset_smap(district: str, first: date, last: date, geometry):
    """Discover SPL3SMP_E granules and retrieve only the requested district window.

    The source HDF5 files are global (hundreds of MB each). Harmony/HOSS is
    mandatory here: a failed subset request never falls back to a full granule.
    A POST processing request is the explicit authorization to retrieve missing
    dates; normal GET/cache reads remain network-free.
    """
    from datetime import datetime
    from harmony import BBox, Client, Collection, Request

    meta = PRODUCTS["smap"]
    root = _granule_dir("smap")
    root.mkdir(parents=True, exist_ok=True)
    bbox = tuple(float(v) for v in geometry.bounds)
    expected = [(first + timedelta(days=i)).isoformat()
        for i in range((last - first).days + 1)]
    local_by_day = {}
    downloaded_days = set()
    for path in root.iterdir():
        if (path.is_file() and "_subsetted" in path.name.casefold()
                and path.suffix.casefold() in {".nc4", ".nc", ".h5"}):
            day = _granule_day("smap", path)
            if day in expected and day not in local_by_day and _verified_granule("smap", path):
                local_by_day[day] = path

    missing = [day for day in expected if day not in local_by_day]
    records = []
    if missing:
        if not (os.getenv("EARTHDATA_TOKEN") or
                (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD"))):
            _progress("smap", district, first.isoformat(), last.isoformat(),
                stage="discovering", phase="authentication_required",
                message="Verified cache is incomplete; Earthdata credentials are required for Harmony subsets.",
                dates_required=len(expected), dates_with_granules=len(local_by_day))
            return list(local_by_day.values()), "cached" if local_by_day else "unavailable", 0, len(local_by_day)
        authenticate()
        records = search_granules(meta["short_name"], meta["version"], bbox,
            (first.isoformat(), last.isoformat()), page_size=2000)
        by_day = {}
        for record in records:
            day = _granule_day("smap", Path(record.get("title", "")))
            if day in missing and record.get("id"):
                by_day.setdefault(day, record)

        granule_records = [by_day[day] for day in missing if day in by_day]
        ids = [record["id"] for record in granule_records]
        discovered_days = {day for day in by_day}
        _progress("smap", district, first.isoformat(), last.isoformat(),
            stage="downloading", phase="harmony_spatial_subset",
            message=f"CMR found {len(ids)} daily granules for {len(discovered_days)} dates; requesting district subsets.",
            granules_discovered=len(records), granules_required=len(ids),
            granules_cached=len(local_by_day), granules_downloaded=0,
            dates_with_granules=len(discovered_days), dates_required=len(expected),
            subset_method="NASA Harmony/HOSS spatial and variable subset")

        token = os.getenv("EARTHDATA_TOKEN")
        auth = None if token else (os.getenv("EARTHDATA_USERNAME"), os.getenv("EARTHDATA_PASSWORD"))
        client = Client(auth=auth, token=token, download_timeout=(10, 90))
        variables = [
            "Soil_Moisture_Retrieval_Data_AM/soil_moisture_dca",
            "Soil_Moisture_Retrieval_Data_AM/retrieval_qual_flag_dca",
            "Soil_Moisture_Retrieval_Data_AM/latitude",
            "Soil_Moisture_Retrieval_Data_AM/longitude",
            "Soil_Moisture_Retrieval_Data_PM/soil_moisture_dca_pm",
            "Soil_Moisture_Retrieval_Data_PM/retrieval_qual_flag_dca_pm",
            "Soil_Moisture_Retrieval_Data_PM/latitude_pm",
            "Soil_Moisture_Retrieval_Data_PM/longitude_pm",
        ]
        batch_size = max(1, min(14, int(os.getenv("FIELD_SHIFT_SMAP_BATCH_DAYS", "7"))))
        records_by_day = {day: by_day[day] for day in discovered_days}
        for offset in range(0, len(discovered_days), batch_size):
            days = sorted(discovered_days)[offset:offset + batch_size]
            batch_records = [records_by_day[day] for day in days]
            batch_ids = [record["id"] for record in batch_records]
            request = Request(collection=Collection(id="C2938664763-NSIDC_CPRD"),
                spatial=BBox(*bbox),
                temporal={"start": datetime.combine(date.fromisoformat(days[0]), datetime.min.time()),
                    "stop": datetime.combine(date.fromisoformat(days[-1]), datetime.max.time()).replace(microsecond=0)},
                variables=variables, granule_id=batch_ids, max_results=len(batch_ids),
                skip_preview=True, format="application/netcdf")
            job_id = client.submit(request)
            client.wait_for_processing(job_id, show_progress=False)
            futures = client.download_all(job_id, directory=str(root), overwrite=False)
            for future in futures:
                value = future.result() if hasattr(future, "result") else future
                path = Path(value) if value else None
                if not path or not path.is_file():
                    continue
                day = _granule_day("smap", path)
                if day not in days or not _verified_granule("smap", path):
                    raise ValueError(f"Harmony returned an invalid or unrequested SMAP subset: {path.name}")
                if day not in local_by_day:
                    downloaded_days.add(day)
                local_by_day.setdefault(day, path)
            _progress("smap", district, first.isoformat(), last.isoformat(),
                stage="downloading", phase="harmony_spatial_subset",
                message=f"Verified Harmony subsets for {len(local_by_day)} requested dates so far.",
                granules_discovered=len(records), granules_required=len(ids),
                granules_cached=sum(day in local_by_day and day not in discovered_days for day in expected),
                granules_downloaded=sum(day in local_by_day for day in days),
                dates_with_granules=len(discovered_days), dates_processed=len(local_by_day),
                dates_required=len(expected))

    paths = [local_by_day[day] for day in expected if day in local_by_day]
    downloaded_count = len(downloaded_days)
    if paths:
        source_status = ("mixed_live_cached" if 0 < downloaded_count < len(paths)
            else "live" if downloaded_count else "cached")
    else:
        source_status = "unavailable"
    _progress("smap", district, first.isoformat(), last.isoformat(),
        stage="discovery_complete", phase="harmony_subset_complete",
        message=f"Prepared {len(paths)} valid spatially subsetted SMAP files; {len(expected)-len(paths)} dates remain missing.",
        granules_discovered=len(records), granules_required=len(records),
        granules_cached=max(0, len(paths)-downloaded_count), granules_downloaded=downloaded_count,
        files_verified=len(paths), files_downloaded=downloaded_count,
        dates_with_granules=len(paths), dates_processed=len(paths), dates_required=len(expected),
        retrieval_method="NASA Harmony/HOSS spatial and variable subset")
    return paths, source_status, downloaded_count, len(records)



def _gdal_executable(name: str) -> str:
    """Locate the OSGeo4W GDAL command-line executable."""
    env_name = "FIELD_SHIFT_" + name.upper()
    configured = os.getenv(env_name)

    candidates = []
    if configured:
        candidates.append(Path(configured))

    root = os.getenv("OSGEO4W_ROOT")
    if root:
        candidates.append(Path(root) / "bin" / f"{name}.exe")

    local_appdata = os.getenv("LOCALAPPDATA")
    if local_appdata:
        candidates.append(
            Path(local_appdata) / "Programs" / "OSGeo4W" / "bin" / f"{name}.exe"
        )

    candidates.extend([
        Path(r"C:\OSGeo4W\bin") / f"{name}.exe",
        Path(r"C:\OSGeo4W64\bin") / f"{name}.exe",
    ])

    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue

    raise FileNotFoundError(
        f"Could not find {name}.exe. Install OSGeo4W or set "
        f"{env_name} to its full executable path."
    )


def _modis_subdataset(container: Path, name_pattern: str):
    """
    Return a MODIS layer readable by Rasterio.

    If Rasterio cannot read the original HDF4 container, use OSGeo4W
    gdalinfo and gdal_translate to create and cache a GeoTIFF.
    """
    import rasterio

    container = Path(container)

    # Reuse a converted layer before invoking GDAL. This matters on hosts where
    # GDAL's HDF4 driver is unavailable but a verified conversion is cached.
    stat = container.stat()
    cache_key = hashlib.sha256(
        f"{container.resolve()}|{stat.st_size}|"
        f"{stat.st_mtime_ns}|{name_pattern}".encode()
    ).hexdigest()[:16]
    output_dir = _root() / "processed" / "modis_subdatasets"
    output_dir.mkdir(parents=True, exist_ok=True)
    output = output_dir / f"{container.stem}_{_slug(name_pattern)}_{cache_key}.tif"
    if output.is_file() and output.stat().st_size > 1024:
        try:
            with rasterio.open(output) as check:
                if check.width > 0 and check.height > 0:
                    return str(output)
        except Exception:
            output.unlink(missing_ok=True)

    # First try Rasterio's native HDF4 support, if available.
    try:
        with rasterio.open(container) as source:
            subdatasets = source.subdatasets

        candidate = next(
            (s for s in subdatasets if name_pattern.casefold() in s.casefold()),
            None,
        )
        if candidate:
            return candidate
    except Exception as exc:
        LOG.info(
            "Rasterio cannot open HDF4 container %s directly: %s",
            container.name, exc
        )

    # Fallback: discover HDF4 subdatasets using OSGeo4W GDAL.
    gdalinfo = _gdal_executable("gdalinfo")
    gdal_translate = _gdal_executable("gdal_translate")

    info_result = subprocess.run(
        [gdalinfo, "-json", str(container)],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    info = json.loads(info_result.stdout)
    metadata = info.get("metadata", {})
    subdataset_metadata = metadata.get("SUBDATASETS", {})

    candidates = [
        value
        for key, value in subdataset_metadata.items()
        if key.endswith("_NAME")
        and name_pattern.casefold() in value.casefold()
    ]

    if not candidates:
        raise ValueError(
            f"MOD13Q1 layer {name_pattern!r} was not found in "
            f"{container.name}. GDAL metadata keys: "
            f"{list(subdataset_metadata.keys())}"
        )

    subdataset = candidates[0]

    LOG.info(
        "Converting MODIS HDF4 layer %s from %s",
        name_pattern, container.name
    )

    try:
        subprocess.run(
            [
                gdal_translate,
                "-of", "GTiff",
                "-co", "COMPRESS=DEFLATE",
                "-co", "TILED=YES",
                subdataset,
                str(output),
            ],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

        # Verify that the generated file is readable by our Rasterio.
        with rasterio.open(output) as check:
            if check.width <= 0 or check.height <= 0:
                raise ValueError("Converted MODIS GeoTIFF has invalid dimensions.")

    except Exception:
        output.unlink(missing_ok=True)
        raise

    return str(output)


def modis_qa_mask(ndvi_raw, detailed_qa, summary_qa):
    """Use the shared strict MOD13 DetailedQA rule and require best SummaryQA."""
    from processing.product_qa import modis_vi_scale_and_mask
    ndvi = np.asarray(ndvi_raw)
    summary = np.asarray(summary_qa)
    if detailed_qa is None:
        return np.zeros(ndvi.shape, dtype=bool)
    if np.asarray(detailed_qa).shape != ndvi.shape or summary.shape != ndvi.shape:
        raise ValueError("MOD13Q1 NDVI, DetailedQA, and SummaryQA arrays must share one grid.")
    _scaled, valid = modis_vi_scale_and_mask(ndvi, detailed_qa, strict=True)
    valid &= np.isfinite(summary) & (summary == 0)
    return valid


def scale_modis_ndvi(ndvi_raw, valid_mask):
    """Convert valid MOD13Q1 int16 NDVI samples to NDVI units using scale 1e-4."""
    raw = np.asarray(ndvi_raw, dtype="float64")
    valid = np.asarray(valid_mask, dtype=bool)
    if raw.shape != valid.shape:
        raise ValueError("NDVI data and QA mask must have identical shapes.")
    return np.where(valid, raw * 0.0001, np.nan)



def _modis_granule_stats(path: Path, geometry, progress_callback=None):
    import rasterio
    from rasterio.mask import mask
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom

    if isinstance(path, dict):
        source_name = path.get("source_name", "AppEEARS area subset")
        ndvi_ds, qa_ds, summary_ds = (path["NDVI"], path["DetailedQA"], path["SummaryQA"])
    else:
        source_name = path.name
        ndvi_ds = _modis_subdataset(path, "250m 16 days NDVI")
        qa_ds = _modis_subdataset(path, "250m 16 days VI Quality")
        summary_ds = _modis_subdataset(path, "250m 16 days pixel reliability")
    if progress_callback:
        progress_callback("extraction", f"Reading MOD13Q1 NDVI and QA layers from {source_name}.")

    def read_layer(layer):
        with rasterio.open(layer) as ds:
            geom = transform_geom(
                "EPSG:4326",
                ds.crs,
                geometry,
                precision=6
            )

            values, transform = mask(
                ds,
                [geom],
                crop=True,
                filled=False,
                all_touched=False
            )

            # Convert unsigned QA data to signed integers
            # before filling masked pixels with -9999.
            data = (
                np.ma.asarray(values[0])
                .astype(np.int32)
                .filled(-9999)
            )

            inside = geometry_mask([geom], out_shape=data.shape, transform=transform,
                all_touched=False, invert=True)
            return data, transform, ds.crs, inside

    raw, ndvi_transform, ndvi_crs, inside = read_layer(ndvi_ds)
    detailed, detailed_transform, detailed_crs, _ = read_layer(qa_ds)
    summary, summary_transform, summary_crs, _ = read_layer(summary_ds)

    # Ensure all MODIS layers have matching spatial dimensions.
    if (raw.shape != detailed.shape or raw.shape != summary.shape or
            ndvi_transform != detailed_transform or ndvi_transform != summary_transform or
            ndvi_crs != detailed_crs or ndvi_crs != summary_crs):
        raise ValueError(
            "MOD13Q1 NDVI and QA layers do not share the same spatial grid."
        )

    if progress_callback:
        progress_callback("qa_filtering", f"Applying MOD13Q1 QA to {int(inside.sum())} district pixels.")
    raw_range = np.isfinite(raw) & (raw >= -2000) & (raw <= 10000)
    qa = detailed.astype("uint16", copy=False)
    stages = [inside, raw_range, (qa & 0b11) == 0, ((qa >> 2) & 0b1111) <= 1,
        ((qa >> 8) & 1) == 0, ((qa >> 10) & 1) == 0,
        ((qa >> 14) & 1) == 0, ((qa >> 15) & 1) == 0, np.isfinite(summary) & (summary == 0)]
    qa_names = ("district_pixels", "ndvi_raw_in_range", "modland_good", "usefulness_at_most_1",
        "adjacent_cloud_clear", "mixed_cloud_clear", "snow_clear", "shadow_clear", "summaryqa_good")
    current = np.ones(raw.shape, dtype=bool)
    qa_counts = {}
    for name, stage_mask in zip(qa_names, stages):
        current &= stage_mask
        qa_counts[name] = int(current.sum())
    valid = modis_qa_mask(raw, detailed, summary)
    valid &= inside
    values = scale_modis_ndvi(raw, valid)
    values = values[np.isfinite(values)]

    with rasterio.open(ndvi_ds) as ds:
        pixel_area = abs(ds.transform.a * ds.transform.e)

        # Use the same pixel-center rule as masking, rather than approximating
        # the number of district pixels from fractional polygon area.
        denominator = int(inside.sum())

    return {
        "sum": float(values.sum()) if values.size else 0.0,
        "count": int(values.size),
        "min": float(values.min()) if values.size else None,
        "max": float(values.max()) if values.size else None,
        "district_pixels": denominator,
        "qa_counts": qa_counts,
        "pixel_area_m2": pixel_area
    }



def _resolve_h5_dataset(group, name, pass_suffix):
    aliases = {"retrieval_qual_flag": "retrieval_quality_flag"}
    bases = [candidate for candidate in (name, aliases.get(name)) if candidate]
    names = [*bases, *(f"{base}_{pass_suffix}" for base in bases)]
    # V006 uses algorithm-specific datasets, and PM datasets carry a _pm suffix.
    for base in bases:
        for algorithm in ("dca", "scav", "scah"):
            names.extend((f"{base}_{algorithm}", f"{base}_{algorithm}_{pass_suffix}"))
    for candidate in names:
        if candidate in group:
            return group[candidate]
    return None


def _read_h5_dataset(group, name, pass_suffix, selection=None):
    dataset = _resolve_h5_dataset(group, name, pass_suffix)
    if dataset is None:
        return None
    return np.asarray(dataset[selection] if selection is not None else dataset)


def _validate_smap_units(group, pass_suffix):
    dataset = _resolve_h5_dataset(group, "soil_moisture", pass_suffix)
    if dataset is None:
        return
    units = dataset.attrs.get("units")
    if isinstance(units, bytes):
        units = units.decode("ascii", errors="replace")
    normalized = str(units or "").casefold().replace(" ", "").replace("^", "")
    supported = {"", "m3/m3", "cm3/cm3", "cm**3/cm**3", "cm3cm-3", "m3m-3"}
    if normalized not in supported:
        raise ValueError(f"Unsupported SMAP soil_moisture units {units!r}; expected a volumetric fraction.")


def smap_quality_mask(moisture, quality):
    if quality is None:
        return np.zeros(np.asarray(moisture).shape, dtype=bool)
    from processing.product_qa import smap_valid_mask
    values = np.asarray(moisture, dtype="float64")
    flags = np.asarray(quality, dtype="uint16")
    valid = smap_valid_mask(values, flags)
    # NSIDC specifically recommends retrieval-quality flag 0 or 8; 8 only
    # denotes a failed freeze/thaw retrieval, which does not invalidate moisture.
    valid &= np.isin(flags, [0, 8])
    valid &= values != -9999.0
    valid &= (values >= 0.02) & (values <= 1.0)
    return valid


def _smap_pass_stats(group, geometry, pass_suffix, progress_callback=None):
    from shapely import contains_xy
    if progress_callback:
        progress_callback("extraction", f"Reading {pass_suffix.upper()} geolocation and district window.")
    latitude = _read_h5_dataset(group, "latitude", pass_suffix)
    longitude = _read_h5_dataset(group, "longitude", pass_suffix)
    if latitude is None or longitude is None:
        return None
    if latitude.shape != longitude.shape:
        raise ValueError("SMAP latitude and longitude grids do not align.")
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("District boundary is empty or invalid; refusing SMAP spatial extraction.")
    inside = np.isfinite(latitude) & np.isfinite(longitude) & (latitude != -9999) & (longitude != -9999)
    inside &= contains_xy(geometry, longitude, latitude)
    rows, columns = np.nonzero(inside)
    valid = np.zeros(inside.shape, dtype=bool)
    if rows.size:
        selection = (slice(int(rows.min()), int(rows.max()) + 1),
            slice(int(columns.min()), int(columns.max()) + 1))
        if progress_callback:
            progress_callback("extraction", f"Reading SMAP retrieval data for {int(inside.sum())} district grid cell(s).")
        _validate_smap_units(group, pass_suffix)
        moisture = _read_h5_dataset(group, "soil_moisture", pass_suffix, selection)
        quality = _read_h5_dataset(group, "retrieval_qual_flag", pass_suffix, selection)
        inside_window = inside[selection]
        if moisture is None or quality is None:
            return None
        if moisture.shape != quality.shape or moisture.shape != inside_window.shape:
            raise ValueError("SMAP soil moisture and quality arrays do not align with the geolocation grid.")
        if progress_callback:
            progress_callback("qa_filtering", f"Applying retrieval flags and fill/range checks to {int(inside_window.sum())} district cell(s).")
        valid_window = inside_window & smap_quality_mask(moisture, quality)
        valid[selection] = valid_window
        values = moisture[valid_window].astype("float64")
    else:
        values = np.array([], dtype="float64")
    return {"values": values, "inside": inside, "valid": valid}


def _read_smap_granule(path: Path, geometry, progress_callback=None):
    import h5py
    passes = {}
    with h5py.File(path, "r") as source:
        for pass_name in ("AM", "PM"):
            group_name = f"Soil_Moisture_Retrieval_Data_{pass_name}"
            if group_name in source:
                stats = _smap_pass_stats(source[group_name], geometry, pass_name.lower(), progress_callback)
                if stats is not None:
                    passes[pass_name.lower()] = stats
    if not passes:
        raise ValueError("SPL3SMP_E file lacks required soil moisture, quality, or geolocation fields.")
    first_pass = next(iter(passes.values()))
    inside_union = np.zeros(first_pass["inside"].shape, dtype=bool)
    valid_union = np.zeros(first_pass["inside"].shape, dtype=bool)
    all_values = []
    output = {"am_mean": None, "pm_mean": None, "valid_observation_count": 0,
              "valid_pixel_count": 0, "district_pixel_count": 0,
              "minimum": None, "maximum": None}
    for pass_name, stats in passes.items():
        if stats["inside"].shape != inside_union.shape or stats["valid"].shape != valid_union.shape:
            raise ValueError("SMAP AM and PM geolocation grids do not align.")
        values = stats["values"]
        output[f"{pass_name}_mean"] = float(values.mean()) if values.size else None
        output["valid_observation_count"] += int(values.size)
        inside_union |= stats["inside"]
        valid_union |= stats["valid"]
        if values.size:
            all_values.append(values)
    combined = np.concatenate(all_values) if all_values else np.array([], dtype="float64")
    output["district_pixel_count"] = int(inside_union.sum())
    output["valid_pixel_count"] = int(valid_union.sum())
    output["mean"] = float(combined.mean()) if combined.size else None
    output["minimum"] = float(combined.min()) if combined.size else None
    output["maximum"] = float(combined.max()) if combined.size else None
    return output


def _round(value, digits=4):
    return round(float(value), digits) if value is not None else None


def process_district(kind: str, district: str, start: str, end: str, geometry):
    if kind not in PRODUCTS:
        raise ValueError("Unsupported satellite product.")
    first, last = _validate_dates(start, end)
    try:
        smap_min_coverage = _smap_minimum_coverage() if kind == "smap" else None
        retrieval = ({"method": "appeears_area_subset", "source": "AppEEARS MOD13Q1.061", "payload_bytes": 0,
            "processing_seconds": 0.0} if kind == "modis" else {})
        _progress(kind, district, start, end, stage="discovering",
            phase="discovery", message="Checking Earthdata access and discovering product granules.",
            granules_discovered=0, granules_required=0, granules_cached=0,
            granules_downloaded=0, granules_processed=0, granules_failed=0,
            failed_granules=[], retry_events=[], retry_count=0,
            **({"payload_bytes": 0} if kind == "modis" else {}))
        subset_entries = None
        if kind == "modis":
            subset_started = time.monotonic()
            expected_subset_days = _expected_modis_dates(first, last)
            try:
                def subset_progress(byte_count, file_count, elapsed):
                    _progress(kind, district, start, end, phase="appeears_downloading",
                        retrieval_method="appeears_area_subset", retrieval_source="AppEEARS MOD13Q1.061",
                        payload_bytes=byte_count, files_downloaded=file_count,
                        retrieval_processing_seconds=elapsed)
                subset_data, retrieval = _appeears_modis_subset(
                    district, expected_subset_days, geometry, subset_progress)
                subset_entries = [{"day": day, "layers": layer_paths,
                    "source_name": f"AppEEARS:{day}", "name": f"MOD13Q1_AppEEARS_{day}"}
                    for day, layer_paths in sorted(subset_data.items())]
                source_status = retrieval["method"]
                paths = subset_entries
                downloaded_count = len(subset_entries) if retrieval["method"] == "appeears_area_subset" else 0
                discovered_count = len(subset_entries)
                _progress(kind, district, start, end, stage="discovering", phase="appeears_subset_complete",
                    message=f"Retrieved and validated {len(subset_entries)} MODIS district/date subset(s) from AppEEARS.",
                    retrieval_method=retrieval["method"], retrieval_source=retrieval["source"],
                    payload_bytes=retrieval["payload_bytes"], retrieval_processing_seconds=retrieval["processing_seconds"],
                    retrieved_layers=retrieval["layers"], retrieved_dates=retrieval["dates"],
                    granules_discovered=len(subset_entries), granules_required=len(expected_subset_days),
                    granules_cached=0 if retrieval["method"] == "appeears_area_subset" else len(subset_entries),
                    granules_downloaded=downloaded_count, files_downloaded=retrieval.get("files_downloaded", 0),
                    files_verified=3 * len(subset_entries), dates_with_granules=len(subset_entries),
                    dates_required=len(expected_subset_days))
            except Exception as subset_exc:
                subset_reason = _safe_error(subset_exc)
                partial_subset_status = processing_status(kind, district, start, end)
                LOG.warning("AppEEARS MODIS spatial subset is incomplete for %s %s..%s; no broader tile download will be started: %s",
                    district, start, end, subset_reason)
                _progress(kind, district, start, end, stage="failed", phase="appeears_subset_incomplete",
                    message="AppEEARS district subset is incomplete; no broader MODIS tile was downloaded.",
                    retrieval_method="appeears_area_subset", retrieval_source="AppEEARS MOD13Q1.061",
                    subset_failure=subset_reason, payload_bytes=partial_subset_status.get("payload_bytes", 0),
                    retrieval_processing_seconds=round(time.monotonic() - subset_started, 3))
                retrieval = {"method": "appeears_area_subset", "source": "AppEEARS MOD13Q1.061",
                    "fallback_reason": subset_reason,
                    "subset_payload_bytes": partial_subset_status.get("payload_bytes", 0),
                    "payload_bytes": partial_subset_status.get("payload_bytes", 0),
                    "files_downloaded": partial_subset_status.get("files_downloaded", 0),
                    "processing_seconds": round(time.monotonic() - subset_started, 3),
                    "layers": list(APPEEARS_MODIS_LAYERS.values()), "dates": expected_subset_days}
                raise RuntimeError(f"Selective AppEEARS MOD13Q1 subset unavailable: {subset_reason}") from subset_exc
        else:
            if kind == "smap":
                paths, source_status, downloaded_count, discovered_count = _discover_and_subset_smap(
                    district, first, last, geometry)
            else:
                paths, source_status, downloaded_count, discovered_count = _discover_and_download(
                    kind, district, first, last, geometry)
        discovery_status = processing_status(kind, district, start, end)
        _progress(kind, district, start, end, stage="processing",
            phase="extraction", message=f"Processing {len(paths)} downloaded or cached granule(s).",
            granules_discovered=discovered_count,
            granules_downloaded=downloaded_count,
            granules_required=discovery_status.get("granules_required", discovered_count),
            granules_cached=discovery_status.get("granules_cached", 0),
            granules_processed=0, granules_failed=len(discovery_status.get("failed_granules", [])),
            dates_with_granules=discovery_status.get("dates_with_granules", 0), dates_processed=0,
            dates_required=discovery_status.get("dates_required", 0))
        grouped = {}
        failures = list(discovery_status.get("failed_granules", []))
        processed_count = 0
        expected = _expected_modis_dates(first, last) if kind == "modis" else [
            (first + timedelta(days=offset)).isoformat() for offset in range((last-first).days + 1)]
        processed_modis_tiles = set()
        for granule_index, path in enumerate(paths, start=1):
            is_subset = kind == "modis" and isinstance(path, dict)
            path_name = path["name"] if is_subset else path.name
            day = path["day"] if is_subset else _granule_day(kind, path)
            if not day:
                failures.append({"granule": path_name, "error": "Could not parse the product observation date."})
                _progress(kind, district, start, end, stage="processing", phase="extraction",
                    message=f"Skipping granule without a parseable date: {path_name}.",
                    granules_failed=len(failures), failed_granules=failures)
                continue
            try:
                if kind == "modis":
                    tile = re.search(r"\.h(\d{2})v(\d{2})\.", path_name)
                    tile_id = (day, tile.group(0)) if tile else (day, path_name)
                    if tile_id in processed_modis_tiles:
                        _progress(kind, district, start, end, stage="processing", phase="extraction",
                            message=f"Skipping duplicate tile {path_name}.", granules_processed=processed_count)
                        continue
                    processed_modis_tiles.add(tile_id)
                cached_stat = None if is_subset else _read_granule_checkpoint(kind, district, path, geometry)
                if cached_stat is not None:
                    stat = cached_stat
                    _progress(kind, district, start, end, stage="processing", phase="checkpoint_reuse",
                        message=f"Reusing processed checkpoint {granule_index}/{len(paths)}: {path_name}.")
                elif kind == "modis":
                    def progress_callback(phase, message):
                        _progress(kind, district, start, end, stage="processing", phase=phase,
                            message=f"Granule {granule_index}/{len(paths)} {path_name}: {message}")
                    stat = _modis_granule_stats({**path["layers"], "source_name": path["source_name"]}
                        if is_subset else path, geometry, progress_callback)
                    if not is_subset:
                        _write_granule_checkpoint(kind, district, path, geometry, stat)
                else:
                    def progress_callback(phase, message):
                        _progress(kind, district, start, end, stage="processing", phase=phase,
                            message=f"Granule {granule_index}/{len(paths)} {path.name}: {message}")
                    stat = _read_smap_granule(path, geometry, progress_callback)
                    _write_granule_checkpoint(kind, district, path, geometry, stat)
                if kind == "modis":
                    bucket = grouped.setdefault(day, {"sum": 0.0, "count": 0, "min": None,
                        "max": None, "district_pixels": 0, "granules": [], "qa_counts": {}})
                    bucket["sum"] += stat["sum"]
                    bucket["count"] += stat["count"]
                    bucket["district_pixels"] += stat["district_pixels"]
                    for name, count in stat.get("qa_counts", {}).items():
                        bucket["qa_counts"][name] = bucket["qa_counts"].get(name, 0) + count
                    bucket["min"] = stat["min"] if bucket["min"] is None else min(bucket["min"], stat["min"]) if stat["min"] is not None else bucket["min"]
                    bucket["max"] = stat["max"] if bucket["max"] is None else max(bucket["max"], stat["max"]) if stat["max"] is not None else bucket["max"]
                    bucket["granules"].append(path_name)
                else:
                    grouped[day] = {**stat, "granules": [path_name]}
                processed_count += 1
            except Exception as exc:
                LOG.exception("Could not process %s granule %s (%s): %s", kind, path_name,
                    type(exc).__name__, _safe_error(exc))
                failures.append({"granule": path_name, "error": _safe_error(exc)})
            _progress(kind, district, start, end, stage="processing",
                phase="extraction", message=f"Processed {processed_count + len(failures)} of {len(paths)} granule(s).",
                granules_processed=processed_count, granules_failed=len(failures), failed_granules=failures,
                dates_processed=len(grouped), dates_required=len(expected))
        _progress(kind, district, start, end, stage="processing", phase="aggregation",
            message=f"Aggregating {len(grouped)} dated granules into {len(expected)} requested observations.",
            granules_processed=processed_count, granules_failed=len(failures), dates_required=len(expected),
            dates_with_granules=len(grouped))
        observations = []
        for day in sorted(expected):
            item = grouped.get(day)
            if kind == "modis":
                count = item["count"] if item else 0
                denominator = item["district_pixels"] if item else 0
                ndvi = item["sum"] / count if count else None
                coverage = min(100.0, count / denominator * 100) if denominator else 0.0
                observations.append({"date": day, "ndvi": _round(ndvi),
                    "valid_pixel_count": count, "district_pixel_count": denominator,
                    "spatial_coverage_percentage": round(coverage, 2),
                    "minimum": _round(item["min"]) if item else None,
                    "maximum": _round(item["max"]) if item else None,
                    "quality_screening_counts": item.get("qa_counts", {}) if item else {},
                    "granules": item["granules"] if item else []})
            else:
                if not item:
                    observations.append({"date": day, "soil_moisture_m3_m3": None,
                        "am_mean_m3_m3": None, "pm_mean_m3_m3": None,
                        "valid_pixel_count": 0, "district_pixel_count": 0,
                        "valid_observation_count": 0, "spatial_coverage_percentage": 0,
                        "coverage_status": "no_observation", "granules": []})
                    continue
                denom = item["district_pixel_count"]
                coverage = round(item["valid_pixel_count"] / denom * 100, 2) if denom else 0.0
                reliable = denom > 0 and item["mean"] is not None and coverage >= smap_min_coverage
                observations.append({"date": day, "soil_moisture_m3_m3": _round(item["mean"]) if reliable else None,
                    "am_mean_m3_m3": _round(item["am_mean"]), "pm_mean_m3_m3": _round(item["pm_mean"]),
                    "partial_sample_mean_m3_m3": None if reliable else _round(item["mean"]),
                    "valid_pixel_count": item["valid_pixel_count"], "district_pixel_count": denom,
                    "valid_observation_count": item["valid_observation_count"],
                    "spatial_coverage_percentage": coverage,
                    "coverage_status": "sufficient" if reliable else "insufficient_spatial_coverage" if denom else "no_district_pixels",
                    "minimum": _round(item["minimum"]), "maximum": _round(item["maximum"]),
                    "granules": item["granules"]})
        observed = [row for row in observations if row.get("ndvi") is not None] if kind == "modis" else [row for row in observations if row.get("soil_moisture_m3_m3") is not None]
        missing = [row["date"] for row in observations if row not in observed]
        partial_spatial = any(row.get("spatial_coverage_percentage", 0) < 100 for row in observed)
        insufficient_coverage_dates = [row["date"] for row in observations
            if kind == "smap" and row.get("coverage_status") in {
                "insufficient_spatial_coverage", "no_district_pixels"}]
        values_key = "ndvi" if kind == "modis" else "soil_moisture_m3_m3"
        values = [row[values_key] for row in observed]
        mean = float(np.mean(values)) if values else None
        _progress(kind, district, start, end, stage="processing", phase="caching",
            message=f"Writing processed summary for {len(observed)}/{len(expected)} valid observation dates.",
            granules_processed=processed_count, granules_failed=len(failures),
            dates_processed=len(observed), dates_required=len(expected))
        meta = PRODUCTS[kind]
        warnings = []
        if missing:
            warnings.append("Temporal coverage is incomplete; missing dates are unavailable and were not filled or interpolated.")
        if partial_spatial:
            warnings.append("Spatial coverage is incomplete after district masking and product quality screening.")
        if insufficient_coverage_dates:
            warnings.append(f"SMAP dates below the configured {smap_min_coverage:g}% spatial coverage threshold are not reported as district means.")
        if kind == "modis":
            warnings.append("MOD13Q1 is a 16-day vegetation-index composite; dates are composite start dates, not daily observations.")
        else:
            warnings.append("SMAP measures near-surface soil moisture and does not represent root-zone moisture or total crop water availability.")
        if observed:
            status_reason = None
        elif source_status == "unavailable":
            status_reason = "No matching local granules are cached and Earthdata credentials are not configured. Add a backend-only EARTHDATA_TOKEN or Earthdata username/password, then retry."
        elif discovered_count == 0:
            status_reason = f"NASA CMR returned no {meta['short_name']} V{meta['version']} granules for the selected district/date range."
        elif failures:
            status_reason = f"No valid district observations were produced. {len(failures)} granule(s) could not be processed; inspect the backend processing error details."
        elif kind == "smap" and insufficient_coverage_dates:
            status_reason = f"SMAP district means are unavailable on {len(insufficient_coverage_dates)} date(s) because valid coverage was below the configured {smap_min_coverage:g}% threshold or the district pixel denominator was zero."
        else:
            status_reason = "Granules were processed, but no district pixels passed the product quality and valid-range filters."
        summary = {"data_status": "available" if observed else "unavailable",
            "partial_success": bool(observed and (missing or partial_spatial or failures)),
            "partial_spatial_coverage": partial_spatial, "warnings": warnings,
            "limitations": ["Prototype district summaries are decision-support context and are not agronomically validated."],
            "district": district,
            "start_date": start, "end_date": end, "product": meta["short_name"],
            "version": meta["version"], "provider": meta["provider"], "variable": meta["variable"],
            "units": meta["units"], "spatial_resolution": meta["spatial_resolution"],
            "measurement_depth": meta.get("measurement_depth"),
            "temporal_resolution": meta["frequency"], "district_mean": _round(mean),
            "minimum": _round(min((row.get("minimum") for row in observed if row.get("minimum") is not None), default=None)),
            "maximum": _round(max((row.get("maximum") for row in observed if row.get("maximum") is not None), default=None)),
            "valid_observation_count": len(observed), "requested_observation_count": len(expected),
            "coverage_percentage": round(len(observed) / len(expected) * 100, 2) if expected else 0,
            "missing_observation_dates": missing, "observations": observations,
            "insufficient_coverage_dates": insufficient_coverage_dates,
            "minimum_spatial_coverage_percentage": smap_min_coverage,
            "granules_discovered": discovered_count,
            "granules_required": discovery_status.get("granules_required", discovered_count),
            "granules_cached": discovery_status.get("granules_cached", 0),
            "granules_downloaded": downloaded_count,
            "files_downloaded": retrieval.get("files_downloaded",
                discovery_status.get("files_downloaded", downloaded_count)),
            "files_verified": discovery_status.get("files_verified",
                discovery_status.get("granules_cached", 0) + downloaded_count),
            "granules_processed": processed_count,
            "granules_failed": len(failures),
            "failed_granules": failures,
            "dates_with_granules": len(grouped),
            "quality_filtering": ("Shared strict MOD13Q1 DetailedQA filter (valid raw range -2000..10000, fill -3000; MODLAND good, usefulness <=1, adjacent/mixed cloud, snow and shadow clear), plus SummaryQA=0; scale factor 0.0001." if kind == "modis" else
                "Shared SMAP retrieval quality/success checks plus NSIDC recommended retrieval_qual_flag values 0 or 8; fill -9999 excluded; valid range 0.02..1.0 m³/m³. AM/PM passes are reported separately and summarized over valid cell observations."),
            "data_status_reason": status_reason,
            "cache_status": "stored", "source_status": source_status,
            "processing_timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "provenance": {"product": meta["short_name"], "version": meta["version"],
                "provider": meta["provider"], "doi": meta["doi"],
                "source_status": source_status,
                "granules": sorted({name for row in observations for name in row.get("granules", [])}),
                "district_extraction": "district polygon center-in-pixel mask; MODIS raster native CRS; SMAP per-pixel latitude/longitude geolocation",
                "quality_filtering": "product-specific QA and fill/valid-range screening",
                "processing_timestamp_utc": datetime.now(timezone.utc).isoformat(),
                "granules_failed": failures}}
        if kind == "modis":
            summary.update({"retrieval_method": retrieval.get("method", "earthdata_full_tile"),
                "retrieval_source": retrieval.get("source", "CMR/Earthdata"),
                "retrieval_task_id": retrieval.get("task_id"),
                "retrieved_dates": retrieval.get("dates", []),
                "retrieved_layers": retrieval.get("layers", []),
                "payload_bytes": retrieval.get("payload_bytes", 0),
                "retrieval_processing_seconds": retrieval.get("processing_seconds", 0.0),
                "retrieval_fallback_reason": retrieval.get("fallback_reason")})
            summary["provenance"].update({key: summary[key] for key in (
                "retrieval_method", "retrieval_source", "retrieval_task_id", "retrieved_dates", "retrieved_layers",
                "payload_bytes", "retrieval_processing_seconds", "retrieval_fallback_reason")})
        path = _summary_path(kind, district, start, end)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(summary, allow_nan=False), encoding="utf-8")
        os.replace(temporary, path)
        has_gaps = bool(missing or partial_spatial or failures)
        _progress(kind, district, start, end,
            stage="completed_with_gaps" if observed and has_gaps else "completed" if observed else "failed",
            message=(f"Processed {len(observed)} valid observation(s) with gaps." if observed and has_gaps
                else f"Processed {len(observed)} valid observation(s)." if observed
                else status_reason),
            phase="completed", granules_discovered=discovered_count,
            granules_required=summary["granules_required"], granules_cached=summary["granules_cached"],
            granules_downloaded=downloaded_count, granules_processed=processed_count,
            granules_failed=len(failures), failed_granules=failures,
            dates_processed=len(observed), dates_required=len(expected),
            data_status=summary["data_status"], error=summary["data_status_reason"])
        return summary
    except Exception as exc:
        reason = _safe_error(exc)
        LOG.exception("Satellite processing failed for %s %s %s..%s (%s): %s",
            kind, district, start, end, type(exc).__name__, reason)
        _progress(kind, district, start, end, stage="failed", message="Processing failed.", error=reason)
        result = unavailable(kind, district, start, end, reason)
        retrieval_info = locals().get("retrieval", {})
        if retrieval_info:
            result.update({"retrieval_method": retrieval_info.get("method"),
                "retrieval_source": retrieval_info.get("source"),
                "payload_bytes": retrieval_info.get("payload_bytes", 0),
                "retrieval_processing_seconds": retrieval_info.get("processing_seconds", 0.0),
                "retrieval_fallback_reason": retrieval_info.get("fallback_reason")})
            processing = processing_status(kind, district, start, end)
            if kind == "modis":
                if retrieval_info.get("method") == "earthdata_full_tile_fallback" and not retrieval_info.get("fallback_completed"):
                    result["payload_bytes"] = retrieval_info.get("subset_payload_bytes", 0) + processing.get("payload_bytes", 0)
                else:
                    result["payload_bytes"] = max(result["payload_bytes"], processing.get("payload_bytes", 0))
                result["retrieval_processing_seconds"] = max(result["retrieval_processing_seconds"],
                    processing.get("retrieval_processing_seconds", 0.0))
            result.setdefault("provenance", {}).update({key: result[key] for key in (
                "retrieval_method", "retrieval_source", "payload_bytes", "retrieval_processing_seconds",
                "retrieval_fallback_reason")})
        return result


def run_queued_process(kind: str, district: str, start: str, end: str, geometry):
    process_district(kind, district, start, end, geometry)


def status():
    return {kind: {"product": meta["short_name"], "version": meta["version"],
        "provider": meta["provider"], "configured": (bool(os.getenv("APPEEARS_USERNAME") and os.getenv("APPEEARS_PASSWORD")) or
            bool(os.getenv("EARTHDATA_TOKEN") or
            (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")))) if kind == "modis" else
            bool(os.getenv("EARTHDATA_TOKEN") or
            (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD"))),
        "access_method": ("AppEEARS MOD13Q1 district/date subset with native-grid validation; failed subsets remain missing"
            if kind == "modis" else
            "Earthdata authentication + CMR discovery + authenticated granule download + local district QA extraction")}
        for kind, meta in PRODUCTS.items()}
