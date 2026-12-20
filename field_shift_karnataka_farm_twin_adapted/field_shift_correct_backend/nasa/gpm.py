"""NASA IMERG Final daily acquisition, district statistics, and processed cache."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from nasa.earthdata import authenticate, search_product
from nasa.cmr import search_collections
from nasa.earthdata import _is_valid_gpm_file

LOG = logging.getLogger("field_shift.gpm")
PRODUCT = "GPM_3IMERGDF"
VERSION = "07"
DOI = "10.5067/GPM/IMERGDF/DAY/07"
PROCESSING_VERSION = "district-zonal-v2-local-grid-affine"
SPATIAL_RESOLUTION = "0.1 degree (~10 km)"
DEFAULT_CACHE = Path(__file__).resolve().parents[1] / ".cache"
CAPABILITIES_URL = "https://harmony.earthdata.nasa.gov/capabilities"
COLLECTION_ID = "C2723754864-GES_DISC"
_progress = {}
_progress_lock = threading.Lock()


def _set_progress(key, **fields):
    if "error" in fields:
        fields["error"] = _redact_diagnostic(fields["error"])
    with _progress_lock:
        _progress[key] = {**_progress.get(key, {}), **fields, "updated_at_utc": datetime.now(timezone.utc).isoformat()}


def _redact_diagnostic(value):
    text = json.dumps(value, default=str)
    for secret in (os.getenv("EARTHDATA_TOKEN"), os.getenv("EARTHDATA_PASSWORD")):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    text = re.sub(r"(?i)(authorization|bearer|password|token)(\s*[:=]\s*|\s+)[^\s,;\"}]+",
                  r"\1\2[REDACTED]", text)
    return text


def processing_status(district: str, start: str, end: str):
    key = cache_key(district, start, end)
    with _progress_lock:
        return dict(_progress.get(key) or {"stage": "idle", "granules_discovered": 0,
            "granules_downloaded": 0, "granules_processed": 0, "granules_failed": 0})


def queue_processing(district: str, start: str, end: str):
    key = cache_key(district, start, end)
    with _progress_lock:
        current = _progress.get(key, {})
        if current.get("stage") in {"queued", "authentication", "discovering_granules",
                "downloading_original_granules", "processing_local_granules"}:
            return False
        _progress[key] = {"stage": "queued", "granules_discovered": 0,
            "granules_downloaded": 0, "granules_processed": 0, "granules_failed": 0,
            "authentication_status": "not_started", "capability_status": "not_checked",
            "updated_at_utc": datetime.now(timezone.utc).isoformat()}
        return True


def run_queued_process(district: str, start: str, end: str, geometry):
    _set_progress(cache_key(district, start, end), stage="starting")
    result = process_district(district, start, end, geometry)
    processing = result.get("processing", {})
    _set_progress(cache_key(district, start, end),
        stage="complete" if result.get("data_status") in {"available", "cached"} and not result.get("partial_success")
              else "partial_success" if result.get("data_status") in {"available", "cached"}
              else "failed",
        data_status=result.get("data_status"), partial_success=bool(result.get("partial_success")),
        error=result.get("unavailable_reason"),
        granules_discovered=processing.get("granules_discovered", 0),
        granules_downloaded=processing.get("granules_downloaded", 0),
        granules_processed=processing.get("granules_processed", 0),
        granules_failed=processing.get("granules_failed", 0))


def collection_capabilities(timeout=15):
    """Return live Harmony capabilities for the pinned IMERG Final collection."""
    import requests
    response = requests.get(CAPABILITIES_URL,
        params={"collectionId": COLLECTION_ID, "version": "3"}, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    spatial = payload.get("spatial", {})
    temporal = payload.get("temporal", {})
    variables = payload.get("variables", {})
    return {"status": "available", "collection_id": COLLECTION_ID,
        "collection_version": "07", "bbox": bool(spatial.get("bbox")),
        "shape": bool(spatial.get("shape")), "temporal": bool(temporal),
        "variable": bool(variables), "formats": payload.get("formats", []),
        "services": payload.get("services", [])}


def cache_root() -> Path:
    return Path(os.getenv("FIELD_SHIFT_CACHE_DIR") or DEFAULT_CACHE) / "gpm"


def download_root() -> Path:
    return cache_root() / "granules"


def legacy_download_root() -> Path:
    """Read-only discovery of files written before GPM used the shared cache."""
    return Path(os.getenv("FIELD_SHIFT_DOWNLOAD_DIR") or Path(__file__).resolve().parents[1] / "downloads") / "gpm_3imergdf_v07"


def credentials_configured() -> bool:
    return bool(os.getenv("EARTHDATA_TOKEN") or (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")))


def cache_key(district: str, start: str, end: str) -> str:
    stable = f"{PRODUCT}|{VERSION}|{district.casefold()}|{start}|{end}|{PROCESSING_VERSION}"
    return hashlib.sha256(stable.encode()).hexdigest()


def cache_file(district: str, start: str, end: str) -> Path:
    return cache_root() / cache_key(district, start, end) / "summary.json"


def load_cached_summary(district: str, start: str, end: str):
    path = cache_file(district, start, end)
    if not path.is_file():
        return None
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("data_status") in {"available", "cached"}:
            result["data_status"] = "cached"
        result["cache_created_at"] = result.get("processed_at_utc")
        return result
    except (OSError, ValueError):
        return None


def _validate_range(start: str, end: str, max_days: int = 366) -> tuple[date, date]:
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except (TypeError, ValueError) as exc:
        raise ValueError("Dates must use YYYY-MM-DD format.") from exc
    if last < first:
        raise ValueError("end_date must be on or after start_date.")
    days = (last - first).days + 1
    if days > max_days:
        raise ValueError(f"GPM requests are limited to {max_days} days per processing request.")
    return first, last


def _daily_date(path: Path, ds) -> str:
    match = re.search(r"3IMERG\.(\d{8})", path.name)
    if match:
        return datetime.strptime(match.group(1), "%Y%m%d").date().isoformat()
    if "time" in ds.coords and ds["time"].size:
        value = np.asarray(ds["time"].values).reshape(-1)[0]
        return (np.datetime_as_string(value, unit="D") if np.issubdtype(np.asarray(value).dtype, np.datetime64)
                else str(value))[:10]
    raise ValueError(f"Cannot determine daily observation date from {path.name} or its time coordinate.")


def _daily_mm(data: np.ndarray, units: str, fill_value=None, scale_factor=1.0, add_offset=0.0):
    """Convert daily IMERG precipitation to mm/day, respecting source units and fill values."""
    values = np.asarray(data, dtype="float64")
    valid = np.isfinite(values)
    if fill_value is not None:
        valid &= values != float(fill_value)
    values = values * float(scale_factor) + float(add_offset)
    normalized = units.lower().replace(" ", "").replace("_", "")
    if normalized in {"mm/day", "mmday-1", "mmd-1", "mmday−1"}:
        factor = 1.0
    elif normalized in {"mm/hr", "mm/hour", "mmh-1", "mmhr-1"}:
        # The daily product can encode a mean rate; only convert when metadata says rate.
        factor = 24.0
    else:
        raise ValueError(f"Unsupported IMERG precipitation units {units!r}; expected mm/day or mm/hr.")
    values *= factor
    valid &= np.isfinite(values) & (values >= 0)
    return np.where(valid, values, np.nan), valid


def district_day_statistics(data, latitudes, longitudes, geometry, units="mm/day", fill_value=None,
                            scale_factor=1.0, add_offset=0.0):
    """Center-in-polygon, cosine-latitude-weighted district mean and valid spatial coverage."""
    from affine import Affine
    from rasterio.features import geometry_mask
    from shapely.geometry import mapping, shape

    geom = shape(geometry) if isinstance(geometry, dict) else geometry
    arr = np.asarray(data)
    lat = np.asarray(latitudes, dtype="float64")
    lon = np.asarray(longitudes, dtype="float64")
    if arr.ndim != 2 or arr.shape != (len(lat), len(lon)):
        raise ValueError(f"Expected precipitation grid (lat, lon), got {arr.shape} for {len(lat)}x{len(lon)} coordinates.")
    if len(lat) < 2 or len(lon) < 2:
        raise ValueError("IMERG grid must contain at least two latitude and longitude coordinates.")
    dlat, dlon = float(np.median(np.diff(lat))), float(np.median(np.diff(lon)))
    if abs(abs(dlat) - 0.1) > 0.02 or abs(abs(dlon) - 0.1) > 0.02:
        raise ValueError("IMERG coordinate spacing is not consistent with the expected 0.1-degree grid.")
    if dlat > 0:
        arr, lat = np.flipud(arr), lat[::-1]
    if dlon < 0:
        arr, lon = np.fliplr(arr), lon[::-1]
    # Build the mask from a local coordinate origin. The global IMERG coordinate
    # vectors are float32; deriving one affine transform from their first cell
    # accumulates rounding error across thousands of columns and can move the
    # rasterized district edge by pixels. Keep every cell whose footprint can
    # intersect the district bbox, then construct the local affine transform.
    minx, miny, maxx, maxy = geom.bounds
    pad_x, pad_y = abs(dlon) / 2 + 1e-6, abs(dlat) / 2 + 1e-6
    lon_idx = np.flatnonzero((lon >= minx - pad_x) & (lon <= maxx + pad_x))
    lat_idx = np.flatnonzero((lat >= miny - pad_y) & (lat <= maxy + pad_y))
    if not lon_idx.size or not lat_idx.size:
        raise ValueError("IMERG grid does not overlap the district bounding box.")
    x0, x1 = int(lon_idx[0]), int(lon_idx[-1]) + 1
    y0, y1 = int(lat_idx[0]), int(lat_idx[-1]) + 1
    arr, lat, lon = arr[y0:y1, x0:x1], lat[y0:y1], lon[x0:x1]
    transform = Affine(abs(dlon), 0, lon[0] - abs(dlon) / 2, 0, -abs(dlat), lat[0] + abs(dlat) / 2)
    if geom.is_empty or not geom.is_valid:
        raise ValueError("District boundary is empty or invalid; refusing to calculate district statistics.")
    inside = geometry_mask([mapping(geom)], arr.shape, transform=transform, invert=True, all_touched=False)
    total_count = int(inside.sum())
    if total_count == 0:
        raise ValueError("No IMERG grid-cell centers intersect the district boundary.")
    daily, valid = _daily_mm(arr, units, fill_value, scale_factor, add_offset)
    valid_inside = inside & valid
    row_weights = np.cos(np.deg2rad(lat))[:, None]
    weights = np.broadcast_to(row_weights, arr.shape)
    denom = float(weights[valid_inside].sum())
    valid_count = int(valid_inside.sum())
    mean = float(np.average(daily[valid_inside], weights=weights[valid_inside])) if valid_count else None
    spatial_coverage = float(weights[valid_inside].sum() / weights[inside].sum() * 100.0)
    return {"mean_precipitation_mm_day": round(mean, 3) if mean is not None else None,
            "valid_pixel_count": valid_count, "district_pixel_count": total_count,
            "spatial_coverage_percentage": round(spatial_coverage, 2),
            "missing_data_percentage": round(100.0 - spatial_coverage, 2),
            "units": "mm/day", "weighting": "cosine-latitude area approximation"}


def _retrieval_count_context(counts, latitudes, longitudes, geometry):
    """Summarize valid half-hour samples per daily pixel; this is context, not a QI score."""
    from affine import Affine
    from rasterio.features import geometry_mask
    from shapely.geometry import mapping, shape
    values=np.asarray(counts,dtype="float64")
    lat=np.asarray(latitudes,dtype="float64"); lon=np.asarray(longitudes,dtype="float64")
    if values.shape!=(len(lat),len(lon)):
        raise ValueError("IMERG precipitation_cnt grid does not match precipitation coordinates.")
    if lat[0]<lat[-1]: values,lat=np.flipud(values),lat[::-1]
    if lon[0]>lon[-1]: values,lon=np.fliplr(values),lon[::-1]
    dx=abs(float(np.median(np.diff(lon)))); dy=abs(float(np.median(np.diff(lat))))
    transform=Affine(dx,0,lon[0]-dx/2,0,-dy,lat[0]+dy/2)
    geom=shape(geometry) if isinstance(geometry,dict) else geometry
    inside=geometry_mask([mapping(geom)],values.shape,transform=transform,invert=True,all_touched=False)
    valid=inside & np.isfinite(values) & (values>=0) & (values<=48)
    return {"mean_valid_halfhour_samples":round(float(np.mean(values[valid])),2) if np.any(valid) else None,
            "retrieval_count_valid_pixel_count":int(valid.sum()),
            "retrieval_count_field_units":"count per day (0-48 half-hour retrievals)"}


def _read_daily_granule(path: Path, geometry):
    import xarray as xr
    with xr.open_dataset(path, decode_cf=True, mask_and_scale=True) as ds:
        if "precipitation" not in ds.data_vars:
            raise ValueError(f"{path.name}: V07 daily variable 'precipitation' not found (found {list(ds.data_vars)}).")
        lat_name = next((n for n in ("lat", "latitude") if n in ds.coords), None)
        lon_name = next((n for n in ("lon", "longitude") if n in ds.coords), None)
        if not lat_name or not lon_name:
            raise ValueError(f"{path.name}: missing 1-D lat/lon coordinates.")
        da = ds["precipitation"]
        extras = [dim for dim in da.dims if dim not in (lat_name, lon_name)]
        for dim in extras:
            if da.sizes[dim] != 1:
                raise ValueError(f"{path.name}: expected one daily slice, got {dim}={da.sizes[dim]}.")
            da = da.isel({dim: 0})
        da = da.transpose(lat_name, lon_name)
        # For geographic grids, bound the array in memory before applying the exact district mask.
        geom = geometry
        lat = np.asarray(ds[lat_name].values)
        lon = np.asarray(ds[lon_name].values)
        values = np.asarray(da.values)
        attrs = dict(da.attrs)
        enc = dict(da.encoding)
        fill = attrs.get("_FillValue", enc.get("_FillValue"))
        if fill is None and "missing_value" in attrs:
            fill = attrs["missing_value"]
        units = attrs.get("units", "")
        scale = attrs.get("scale_factor", enc.get("scale_factor", 1.0))
        offset = attrs.get("add_offset", enc.get("add_offset", 0.0))
        # xarray has already applied CF scale/offset when decoding; don't apply them twice.
        if da.encoding.get("scale_factor") is not None:
            scale = 1.0
        if da.encoding.get("add_offset") is not None:
            offset = 0.0
        stats = district_day_statistics(values, lat, lon, geom, units, fill, scale, offset)
        quality_field = "precipitation_cnt" if "precipitation_cnt" in ds.data_vars else None
        if quality_field:
            count_da=ds[quality_field]
            for dim in [d for d in count_da.dims if d not in (lat_name,lon_name)]:
                if count_da.sizes[dim] != 1:
                    raise ValueError(f"{path.name}: unexpected count field dimension {dim}={count_da.sizes[dim]}.")
                count_da=count_da.isel({dim:0})
            count_da=count_da.transpose(lat_name,lon_name)
            counts=np.asarray(count_da.values,dtype="float64")
            count_fill=count_da.attrs.get("_FillValue",count_da.encoding.get("_FillValue"))
            if count_fill is not None: counts[counts==float(count_fill)]=np.nan
            stats.update(_retrieval_count_context(counts,lat,lon,geom))
        return _daily_date(path, ds), stats, {"source_variable": "precipitation", "source_units": units,
            "file": path.name, "fill_value": fill, "scale_factor_applied": "CF-decoded by xarray" if enc.get("scale_factor") else scale,
            "quality_context_field":quality_field,
            "quality_context_note":"precipitation_cnt is the number of valid half-hour retrievals; it is reported as coverage context, not used as a quality index" if quality_field else "No precipitation_cnt field in subset; no count-based filtering applied",
            "run": "Final"}


def _retry(action, label, attempts=3):
    last = None
    for attempt in range(attempts):
        try:
            return action()
        except Exception as exc:
            last = exc
            if attempt + 1 < attempts:
                wait = 2 ** attempt
                LOG.warning("GPM %s failed (attempt %s/%s): %s; retrying in %ss", label, attempt + 1, attempts, exc, wait)
                time.sleep(wait)
    raise RuntimeError(f"NASA GPM {label} failed after {attempts} attempts: {last}") from last


def _granule_day(granule) -> str | None:
    try:
        text = " ".join(str(link) for link in granule.data_links())
    except (AttributeError, TypeError):
        text = str(granule)
    match = re.search(r"(?:3IMERG|GPM)[^0-9]{0,12}(\d{8})", text)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y%m%d").date().isoformat()
    except ValueError:
        return None


def _granule_id(granule):
    return (getattr(granule, "concept_id", None) or getattr(granule, "id", None)
            or (granule.get("meta", {}).get("concept-id") if hasattr(granule, "get") else None))


def _download_spatial_subsets(granules, bbox, start: date, end: date, destination: Path):
    """Use NASA Harmony/HOSS to subset variable and bounding box before download."""
    try:
        from harmony import BBox, Client, Collection, Request
    except ImportError as exc:
        raise RuntimeError("harmony-py is required for NASA GES DISC spatial subsetting. Install it with: pip install harmony-py") from exc
    collections = search_collections(PRODUCT, VERSION)
    collection = next((item for item in collections if str(item.get("version_id", VERSION)).lstrip("0") == VERSION.lstrip("0")), None)
    if not collection:
        raise RuntimeError("NASA CMR did not return the GPM_3IMERGDF V07 collection required by Harmony.")
    granule_ids = [_granule_id(item) for item in granules]
    granule_ids = [value for value in granule_ids if value]
    if not granule_ids:
        raise RuntimeError("CMR granules did not include concept IDs required to request Harmony subsets.")
    destination.mkdir(parents=True, exist_ok=True)
    token = os.getenv("EARTHDATA_TOKEN")
    auth = None if token else (os.getenv("EARTHDATA_USERNAME"), os.getenv("EARTHDATA_PASSWORD"))
    client = Client(auth=auth, token=token, download_timeout=(10, 90))
    request = Request(collection=Collection(id=collection["id"]), spatial=BBox(*bbox),
        temporal={"start": datetime.combine(start, datetime.min.time()),
                  "stop": datetime.combine(end, datetime.max.time()).replace(microsecond=0)},
        variables=["precipitation", "precipitation_cnt"], granule_id=granule_ids,
        max_results=len(granule_ids), skip_preview=True,
        format="application/netcdf")
    job_id = client.submit(request)
    try:
        client.wait_for_processing(job_id, show_progress=False)
    except Exception as exc:
        # Harmony errors often carry the actionable per-granule cause in status.errors.
        # Never log request headers, URLs with credentials, or the token itself.
        try:
            state = client.status(job_id)
            safe = {key: state.get(key) for key in ("status", "message", "progress", "errors", "num_input_granules")}
        except Exception as status_exc:
            safe = {"status_lookup_error": str(status_exc)}
        LOG.error("Harmony GPM job failed: endpoint=%s collection=%s collection_version=%s job_id=%s "
                  "bbox=%s temporal=%s variables=%s granules=%d diagnostic=%s",
                  CAPABILITIES_URL, collection["id"], VERSION, job_id, bbox,
                  {"start": start.isoformat(), "stop": end.isoformat()},
                  ["precipitation", "precipitation_cnt"], len(granule_ids),
                  _redact_diagnostic({"exception": str(exc), "status": safe}))
        raise RuntimeError(f"Harmony job {job_id} failed; safe status details were written to backend logs: {exc}") from exc
    futures = client.download_all(job_id, directory=str(destination), overwrite=False)
    files = []
    for future in futures:
        item = future.result() if hasattr(future, "result") else future
        if item:
            files.append(Path(item))
    return files, granule_ids, job_id


def status():
    root = download_root()
    granules = []
    for location in dict.fromkeys((root, legacy_download_root())):
        if location.exists():
            granules.extend(list(location.rglob("*.nc4")) + list(location.rglob("*.nc")))
    cache_dir = cache_root()
    summaries = list(cache_dir.glob("*/summary.json")) if cache_dir.exists() else []
    usable_summaries = 0
    for path in summaries:
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("data_status") in {"available", "cached"}:
                usable_summaries += 1
        except (OSError, ValueError):
            continue
    return {"product": PRODUCT, "version": VERSION, "run": "Final", "doi": DOI,
        "authentication_configured": credentials_configured(),
        "downloaded_granule_count": len(granules), "processed_summary_count": usable_summaries,
        "unavailable_cached_summary_count": len(summaries)-usable_summaries,
        "data_status": "available" if usable_summaries else "unavailable",
        "download_directory": str(root), "spatial_resolution": SPATIAL_RESOLUTION,
        "temporal_resolution": "daily", "variable": "precipitation", "units": "mm/day",
        "access_method": "NASA CMR discovery + Harmony/HOSS spatial, temporal and variable subset + local district clip",
        "harmony_collection_id": COLLECTION_ID}


def process_district(district: str, start: str, end: str, geometry):
    processing_started = time.monotonic()
    first, last = _validate_range(start, end)
    cached = load_cached_summary(district, start, end)
    if cached:
        return cached
    bbox = tuple(float(v) for v in geometry.bounds) if hasattr(geometry, "bounds") else None
    if bbox is None:
        from shapely.geometry import shape
        bbox = tuple(float(v) for v in shape(geometry).bounds)
    temporal = (start, end)
    try:
        directory = download_root() / _district_slug(district)
        directory.mkdir(parents=True, exist_ok=True)
        requested = { (first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1) }
        local_by_day = {}
        legacy_directory = legacy_download_root() / _district_slug(district)
        candidates = list(directory.glob("*.nc4")) + list(directory.glob("*.nc"))
        if legacy_directory.exists():
            candidates += list(legacy_directory.glob("*.nc4")) + list(legacy_directory.glob("*.nc"))
        for candidate in candidates:
            if not _is_valid_gpm_file(candidate):
                continue
            found = re.search(r"3IMERG\.(\d{8})", candidate.name)
            if found:
                day = datetime.strptime(found.group(1), "%Y%m%d").date().isoformat()
                if day in requested:
                    local_by_day[day] = candidate
        missing = requested - set(local_by_day)
        granules = []
        granule_ids = []
        harmony_job = None
        downloaded = []
        failures = []
        harmony_subset_failures = []
        capability = {"status": "not_checked"}
        if missing:
            if not credentials_configured():
                return unavailable(district, start, end,
                    "NASA Earthdata credentials are not configured. Set EARTHDATA_TOKEN or EARTHDATA_USERNAME and EARTHDATA_PASSWORD in the backend .env file, then retry.")
            _set_progress(cache_key(district, start, end), stage="authentication", granules_discovered=0,
                granules_downloaded=0, granules_processed=0, granules_failed=0,
                authentication_status="checking", capability_status="checking", batch_size_days=int(os.getenv("FIELD_SHIFT_GPM_BATCH_DAYS", "7")))
            try:
                _retry(lambda: authenticate(), "authentication")
                auth_status = "authenticated"
            except Exception as exc:
                _set_progress(cache_key(district, start, end), stage="authentication_failed", authentication_status="failed", error=str(exc))
                return unavailable(district, start, end, f"Earthdata authentication failed: {exc}")
            try:
                capability = collection_capabilities()
                cap_status = "available"
            except Exception as exc:
                # Capability discovery is diagnostic. The Harmony request itself is
                # still attempted, and no full-granule fallback is made on failure.
                cap_status = "unavailable"
                LOG.warning("GPM Harmony capabilities lookup failed for collection %s: %s", COLLECTION_ID, exc)
            _set_progress(cache_key(district, start, end), stage="discovering_granules", authentication_status=auth_status,
                capability_status=cap_status, capability=capability)
            batch_days = max(1, min(14, int(os.getenv("FIELD_SHIFT_GPM_BATCH_DAYS", "7"))))
            cursor = first
            while cursor <= last:
                batch_end = min(last, cursor + timedelta(days=batch_days - 1))
                batch_missing = {d for d in missing if cursor.isoformat() <= d <= batch_end.isoformat()}
                if batch_missing:
                    try:
                        batch = _retry(lambda: search_product(PRODUCT, VERSION, bbox,
                            (cursor.isoformat(), batch_end.isoformat()), len(batch_missing) + 2),
                            f"CMR discovery {cursor}..{batch_end}")
                        batch = [g for g in batch if _granule_day(g) in batch_missing]
                        granules.extend(batch)
                        granule_ids.extend([_granule_id(g) for g in batch if _granule_id(g)])
                        _set_progress(cache_key(district, start, end), stage="downloading_spatial_subsets",
                            granules_discovered=len(granules), batch_start=cursor.isoformat(), batch_end=batch_end.isoformat())
                        try:
                            subset_result = _retry(lambda: _download_spatial_subsets(
                                batch, bbox, cursor, batch_end, directory),
                                f"Harmony spatial subset {cursor}..{batch_end}") if batch else ([], [], None)
                        except Exception as subset_error:
                            # A failed subset must not silently expand to global files.
                            LOG.warning("Harmony subset failed; no full GPM granules will be downloaded for %s..%s: %s",
                                cursor, batch_end, _redact_diagnostic(str(subset_error)))
                            harmony_subset_failures.append({"start": cursor.isoformat(),
                                "end": batch_end.isoformat(), "error": _redact_diagnostic(str(subset_error))})
                            subset_result = ([], [], None)
                        files, subset_ids, harmony_job = subset_result
                        granule_ids.extend(value for value in subset_ids if value not in granule_ids)
                        downloaded.extend(files)
                        # Validate each retrieved NetCDF and map it to its product day.
                        for path in files:
                            try:
                                import xarray as xr
                                with xr.open_dataset(path, decode_cf=True, mask_and_scale=True) as ds:
                                    if "precipitation" not in ds.data_vars:
                                        raise ValueError("missing precipitation variable")
                                    _daily_date(Path(path), ds)
                            except Exception as exc:
                                failures.append({"file": Path(path).name, "stage": "validation", "reason": str(exc)})
                                LOG.exception("Invalid downloaded GPM granule %s", path)
                        _set_progress(cache_key(district, start, end), granules_downloaded=len(downloaded),
                            granules_failed=len(failures))
                    except Exception as exc:
                        failures.append({"batch": f"{cursor}..{batch_end}", "stage": "download", "reason": str(exc)})
                        LOG.exception("GPM Harmony subset batch failed for %s..%s", cursor, batch_end)
                cursor = batch_end + timedelta(days=1)
            if not granules and not local_by_day:
                return unavailable(district, start, end,
                    "NASA CMR returned no GPM IMERG Final V07 granules for this date range. Final Run has a multi-month latency; no Early/Late substitution was made.")
        paths = list(dict.fromkeys([*local_by_day.values(), *downloaded]))
        if not paths:
            detail = "; ".join(item.get("error", "Harmony subset failed") for item in harmony_subset_failures)
            reason = "NASA GPM spatial subset service returned no files; full global granules were not downloaded."
            if detail:
                reason += " " + detail
            return unavailable(district, start, end, reason)
        observations = []
        provenance = []
        for path in paths:
            path = Path(path)
            try:
                day, stats, source = _read_daily_granule(path, geometry)
                if day in requested:
                    if not re.search(r"3IMERG\.\d{8}", path.name):
                        suffix = ".nc4" if path.suffix.lower() == ".nc4" else ".nc"
                        named_path = directory / f"3IMERG.{day.replace('-', '')}.subset{suffix}"
                        if not named_path.exists():
                            path.replace(named_path)
                            path = named_path
                            source["file"] = path.name
                    observations.append({"date": day, **stats})
                    provenance.append(source)
                _set_progress(cache_key(district, start, end), stage="processing_local_granules",
                    granules_processed=len(provenance), granules_downloaded=len(downloaded),
                    granules_discovered=len(granules), granules_failed=len(failures))
            except Exception as exc:
                LOG.exception("Could not process GPM granule %s", path)
                failures.append({"file": path.name, "reason": str(exc)})
        observations.sort(key=lambda x: x["date"])
        # Include explicit nulls for missing days, never interpreting gaps as zero rainfall.
        by_day = {row["date"]: row for row in observations}
        observations = [by_day.get(day, {"date": day, "mean_precipitation_mm_day": None,
            "valid_pixel_count": 0, "district_pixel_count": None,
            "spatial_coverage_percentage": 0.0, "missing_data_percentage": 100.0,
            "units": "mm/day", "weighting": "cosine-latitude area approximation"})
            for day in sorted(requested)]
        valid = [row for row in observations if row["mean_precipitation_mm_day"] is not None]
        requested_days = len(observations)
        temporal_coverage = len(valid) / requested_days * 100 if requested_days else 0.0
        spatial_coverage = float(np.mean([row["spatial_coverage_percentage"] for row in valid])) if valid else 0.0
        total = float(sum(row["mean_precipitation_mm_day"] for row in valid)) if valid else None
        daily_values = [row["mean_precipitation_mm_day"] for row in valid]
        source_status = "cached" if not downloaded else "mixed_live_cached" if local_by_day else "live_nasa"
        result = {"district": district, "source": "NASA GPM IMERG", "product": PRODUCT,
            "version": VERSION, "run": "Final", "doi": DOI, "start_date": start,
            "end_date": end, "spatial_resolution": SPATIAL_RESOLUTION,
            "temporal_resolution": "daily", "variable": "precipitation",
            "variable_description": "Daily mean precipitation rate expressed as daily amount",
            "units": "mm/day", "mean_daily_precipitation_mm": round(float(np.mean(daily_values)), 3) if valid else None,
            "period_total_precipitation_mm": round(total, 3) if total is not None else None,
            "minimum_daily_precipitation_mm": round(float(min(daily_values)), 3) if valid else None,
            "maximum_daily_precipitation_mm": round(float(max(daily_values)), 3) if valid else None,
            "valid_observation_days": len(valid), "requested_observation_days": requested_days,
            "coverage_percentage": round(temporal_coverage, 2),
            "mean_spatial_coverage_percentage": round(spatial_coverage, 2),
            "data_status": ("cached" if source_status == "cached" else "available") if valid else "unavailable",
            "source_status": source_status, "observations": observations,
            "provenance": {"provider": "NASA GES DISC via CMR and NASA Harmony/HOSS subsets", "product": PRODUCT,
                "version": VERSION, "doi": DOI, "run": "Final", "processing_version": PROCESSING_VERSION,
                "processing_method": "cosine-latitude weighted mean of valid 0.1-degree pixel centers within district; sum of daily district means for period total",
                "downloaded_files": len(downloaded), "cached_subset_files": len(local_by_day),
                "subset_payload_bytes": sum(Path(path).stat().st_size for path in downloaded if Path(path).is_file()),
                "processing_seconds": round(time.monotonic() - processing_started, 3),
                "granule_ids": granule_ids, "harmony_job_id": harmony_job,
                "collection_id": COLLECTION_ID, "harmony_capabilities": capability,
                "retrieval_method": "NASA Harmony bbox/time/variable subset only; exact district polygon applied locally",
                "harmony_subset_failures": harmony_subset_failures,
                "processed_at_utc": datetime.now(timezone.utc).isoformat(), "granules": provenance,
                "failures": failures, "spatial_subset": "Harmony bounding box followed by exact local district polygon mask"}}
        result["processed_at_utc"] = result["provenance"]["processed_at_utc"]
        missing_dates = sorted(requested - {row["date"] for row in valid})
        result["missing_observation_dates"] = missing_dates
        result["warnings"] = ([f"{len(missing_dates)} requested day(s) had no valid Final Run observation. Final latency or missing granules may be responsible; no Early/Late substitution was made."] if missing_dates else [])
        result["processing"] = {"authentication_status": "authenticated" if missing else "cached",
            "capability_status": cap_status if missing else "not_needed", "granules_discovered": len(granules),
            "granules_downloaded": len(downloaded), "granules_processed": len(provenance),
            "granules_failed": len(failures), "stage": "complete" if valid else "partial_or_failed"}
        if valid and missing_dates:
            result["data_status"] = "available" if source_status != "cached" else "cached"
            result["partial_success"] = True
        elif valid:
            result["partial_success"] = False
        _set_progress(cache_key(district, start, end), stage="complete" if not missing_dates else "partial_success",
            granules_discovered=len(granules), granules_downloaded=len(downloaded),
            granules_processed=len(provenance), granules_failed=len(failures),
            authentication_status="authenticated" if missing else "cached", capability_status=cap_status if missing else "not_needed")
        if not valid:
            result["unavailable_reason"] = "No granules were successfully processed for the requested district and date range."
        path = cache_file(district, start, end)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(result, indent=2, default=str), encoding="utf-8")
        tmp.replace(path)
        return result
    except Exception as exc:
        LOG.exception("GPM retrieval/processing failed for %s %s..%s", district, start, end)
        return unavailable(district, start, end, str(exc))


def unavailable(district: str, start: str, end: str, reason: str):
    try:
        requested_days = max(0, (date.fromisoformat(end) - date.fromisoformat(start)).days + 1)
    except (TypeError, ValueError):
        requested_days = 0
    progress = processing_status(district, start, end)
    return {"district": district, "source": "NASA GPM IMERG", "product": PRODUCT,
        "version": VERSION, "run": "Final", "doi": DOI, "start_date": start, "end_date": end,
        "spatial_resolution": SPATIAL_RESOLUTION, "temporal_resolution": "daily",
        "variable": "precipitation", "units": "mm/day", "mean_daily_precipitation_mm": None,
        "period_total_precipitation_mm": None, "minimum_daily_precipitation_mm": None,
        "maximum_daily_precipitation_mm": None, "valid_observation_days": 0,
        "requested_observation_days": requested_days, "coverage_percentage": 0,
        "mean_spatial_coverage_percentage": 0, "data_status": "unavailable", "partial_success": False,
        "processing": {"authentication_status": progress.get("authentication_status", "not_started"),
            "capability_status": progress.get("capability_status", "not_checked"),
            "granules_discovered": progress.get("granules_discovered", 0),
            "granules_downloaded": progress.get("granules_downloaded", 0),
            "granules_processed": progress.get("granules_processed", 0),
            "granules_failed": progress.get("granules_failed", 0), "stage": progress.get("stage", "unavailable")},
        "unavailable_reason": reason, "observations": [], "provenance": {
            "provider": "NASA GES DISC via CMR and authenticated NASA Harmony/HOSS spatial subsets", "processing_version": PROCESSING_VERSION,
            "processed_at_utc": datetime.now(timezone.utc).isoformat()}}


def get_or_process(district, start, end, geometry):
    return load_cached_summary(district, start, end) or process_district(district, start, end, geometry)


def _district_slug(district: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", district.casefold()).strip("_")
