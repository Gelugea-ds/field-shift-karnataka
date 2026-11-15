"""District MODIS NDVI composites and SMAP surface-soil-moisture summaries.

Original NASA granules are downloaded only after an explicit process request. GET
requests read processed summaries from the local cache and never start a job.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import subprocess

import numpy as np

from nasa.earthdata import authenticate, search_product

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
_jobs: dict[str, dict] = {}
_lock = threading.Lock()


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", value.casefold()).strip("_")


def _safe_error(value) -> str:
    text = str(value)
    for secret in (os.getenv("EARTHDATA_TOKEN"), os.getenv("EARTHDATA_PASSWORD")):
        if secret:
            text = text.replace(secret, "[REDACTED]")
    return re.sub(r"(?i)(authorization|bearer|password|token)(\s*[:=]\s*|\s+)[^\s,;\"}]+",
        r"\1\2[REDACTED]", text)


def _key(kind: str, district: str, start: str, end: str) -> str:
    return hashlib.sha256(f"{kind}|{district.casefold()}|{start}|{end}|district-v1".encode()).hexdigest()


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


def _read_cached(kind: str, district: str, start: str, end: str):
    path = _summary_path(kind, district, start, end)
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if result.get("observations"):
            metadata = PRODUCTS[kind]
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
        return dict(_jobs.get(key) or {"stage": "idle", "granules_discovered": 0,
            "granules_downloaded": 0, "granules_processed": 0, "granules_failed": 0})


def queue_processing(kind: str, district: str, start: str, end: str) -> bool:
    key = _key(kind, district, start, end)
    with _lock:
        if _jobs.get(key, {}).get("stage") in {"queued", "authentication", "discovering",
                "downloading", "processing"}:
            return False
        _jobs[key] = {"stage": "queued", "granules_discovered": 0,
            "granules_downloaded": 0, "granules_processed": 0, "granules_failed": 0,
            "updated_at_utc": datetime.now(timezone.utc).isoformat()}
        return True


def _progress(kind: str, district: str, start: str, end: str, **fields):
    key = _key(kind, district, start, end)
    with _lock:
        _jobs[key] = {**_jobs.get(key, {}), **fields,
            "updated_at_utc": datetime.now(timezone.utc).isoformat()}


def _granule_day(kind: str, path: Path):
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


def _discover_and_download(kind: str, district: str, first: date, last: date, geometry):
    root = _granule_dir(kind)
    root.mkdir(parents=True, exist_ok=True)
    local = [path for path in root.iterdir() if path.is_file()
             if (day := _granule_day(kind, path)) and _granule_matches_range(kind, day, first, last)]
    meta = PRODUCTS[kind]
    has_credentials = bool(os.getenv("EARTHDATA_TOKEN") or
        (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD")))
    if not has_credentials:
        unique_local = list(dict.fromkeys(local))
        return unique_local, "cached" if local else "unavailable", 0, len(unique_local)
    authenticate()
    minx, miny, maxx, maxy = geometry.bounds
    granules = search_product(meta["short_name"], meta["version"],
        (minx, miny, maxx, maxy), (first.isoformat(), last.isoformat()), count=2000)
    if not granules:
        unique_local = list(dict.fromkeys(local))
        return unique_local, "cached" if local else "live", 0, 0
    _progress(kind, district, first.isoformat(), last.isoformat(), stage="downloading",
        granules_discovered=len(granules), granules_downloaded=0,
        granules_processed=0, granules_failed=0)
    import earthaccess
    existing_names = {path.name for path in local}
    pending = []
    for granule in granules:
        try:
            names = [Path(link.split("?", 1)[0]).name for link in granule.data_links()]
        except (AttributeError, TypeError):
            names = []
        if not names or any(name not in existing_names for name in names):
            pending.append(granule)
    downloaded = earthaccess.download(pending, local_path=str(root)) if pending else []
    paths = []
    def collect(item):
        if item is None:
            return
        if isinstance(item, (tuple, list)):
            for child in item:
                collect(child)
        else:
            path = Path(item)
            if path.is_file() and path.stat().st_size > 1024:
                paths.append(path)
    collect(downloaded)
    newly_downloaded = list(dict.fromkeys(paths))
    # earthaccess may return None for a cached granule; collect CMR filenames present locally.
    for granule in granules:
        try:
            for link in granule.data_links():
                path = root / Path(link.split("?", 1)[0]).name
                if path.is_file() and path.stat().st_size > 1024:
                    paths.append(path)
        except (AttributeError, TypeError):
            continue
    unique = list(dict.fromkeys([*local, *paths]))
    relevant = [path for path in unique if (day := _granule_day(kind, path))
            and _granule_matches_range(kind, day, first, last)]
    source_status = "mixed_live_cached" if local and newly_downloaded else "cached" if local and not newly_downloaded else "live"
    return relevant, source_status, len(newly_downloaded), len(granules)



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
        if candidate.is_file():
            return str(candidate)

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

    # Include source modification information in the cache key.
    stat = container.stat()
    cache_key = hashlib.sha256(
        f"{container.resolve()}|{stat.st_size}|"
        f"{stat.st_mtime_ns}|{name_pattern}".encode()
    ).hexdigest()[:16]

    output_dir = _root() / "processed" / "modis_subdatasets"
    output_dir.mkdir(parents=True, exist_ok=True)

    output = output_dir / (
        f"{container.stem}_{_slug(name_pattern)}_{cache_key}.tif"
    )

    if output.is_file() and output.stat().st_size > 1024:
        try:
            with rasterio.open(output) as check:
                if check.width > 0 and check.height > 0:
                    return str(output)
        except Exception:
            output.unlink(missing_ok=True)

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



def _modis_granule_stats(path: Path, geometry):
    import rasterio
    from rasterio.mask import mask
    from rasterio.warp import transform_geom

    ndvi_ds = _modis_subdataset(path, "250m 16 days NDVI")
    qa_ds = _modis_subdataset(path, "250m 16 days VI Quality")
    summary_ds = _modis_subdataset(
        path, "250m 16 days pixel reliability"
    )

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

            return data, transform, ds.crs

    raw, ndvi_transform, ndvi_crs = read_layer(ndvi_ds)
    detailed, detailed_transform, detailed_crs = read_layer(qa_ds)
    summary, summary_transform, summary_crs = read_layer(summary_ds)

    # Ensure all MODIS layers have matching spatial dimensions.
    if (raw.shape != detailed.shape or raw.shape != summary.shape or
            ndvi_transform != detailed_transform or ndvi_transform != summary_transform or
            ndvi_crs != detailed_crs or ndvi_crs != summary_crs):
        raise ValueError(
            "MOD13Q1 NDVI and QA layers do not share the same spatial grid."
        )

    valid = modis_qa_mask(raw, detailed, summary)
    values = scale_modis_ndvi(raw, valid)
    values = values[np.isfinite(values)]

    from shapely.geometry import shape, box

    with rasterio.open(ndvi_ds) as ds:
        projected = shape(
            transform_geom(
                "EPSG:4326",
                ds.crs,
                geometry,
                precision=6
            )
        )

        pixel_area = abs(ds.transform.a * ds.transform.e)

        # Count district pixels intersecting this MODIS tile.
        denominator = max(
            0,
            int(round(
                projected.intersection(box(*ds.bounds)).area
                / pixel_area
            ))
        )

    return {
        "sum": float(values.sum()) if values.size else 0.0,
        "count": int(values.size),
        "min": float(values.min()) if values.size else None,
        "max": float(values.max()) if values.size else None,
        "district_pixels": denominator,
        "pixel_area_m2": pixel_area
    }



def _read_h5_dataset(group, name):
    aliases = {"retrieval_qual_flag": "retrieval_quality_flag"}
    names = [name, aliases.get(name)]
    names = [candidate for candidate in names if candidate]
    for candidate in names:
        if candidate in group:
            return np.asarray(group[candidate])
    if name in group:
        return np.asarray(group[name])
    # HDF files vary in whether the public variable names link to algorithm-specific arrays.
    for base_name in names:
        for candidate in (f"{base_name}_dca", f"{base_name}_scav", f"{base_name}_scah"):
            if candidate in group:
                return np.asarray(group[candidate])
    return None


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


def _smap_pass_stats(group, geometry):
    from shapely import contains_xy
    moisture = _read_h5_dataset(group, "soil_moisture")
    quality = _read_h5_dataset(group, "retrieval_qual_flag")
    latitude = _read_h5_dataset(group, "latitude")
    longitude = _read_h5_dataset(group, "longitude")
    if moisture is None or quality is None or latitude is None or longitude is None:
        return None
    if moisture.shape != quality.shape or moisture.shape != latitude.shape or moisture.shape != longitude.shape:
        raise ValueError("SMAP soil moisture, quality, latitude and longitude grids do not align.")
    if geometry.is_empty or not geometry.is_valid:
        raise ValueError("District boundary is empty or invalid; refusing SMAP spatial extraction.")
    inside = np.isfinite(latitude) & np.isfinite(longitude) & (latitude != -9999) & (longitude != -9999)
    inside &= contains_xy(geometry, longitude, latitude)
    valid = inside & smap_quality_mask(moisture, quality)
    values = moisture[valid].astype("float64")
    return {"values": values, "inside": inside, "valid": valid}


def _read_smap_granule(path: Path, geometry):
    import h5py
    passes = {}
    with h5py.File(path, "r") as source:
        for pass_name in ("AM", "PM"):
            group_name = f"Soil_Moisture_Retrieval_Data_{pass_name}"
            if group_name in source:
                stats = _smap_pass_stats(source[group_name], geometry)
                if stats is not None:
                    passes[pass_name.lower()] = stats
    if not passes:
        raise ValueError("SPL3SMP_E file lacks required soil moisture, quality, or geolocation fields.")
    inside = next(iter(passes.values()))["inside"]
    valid_union = np.zeros(inside.shape, dtype=bool)
    all_values = []
    output = {"am_mean": None, "pm_mean": None, "valid_observation_count": 0,
              "valid_pixel_count": 0, "district_pixel_count": int(inside.sum()),
              "minimum": None, "maximum": None}
    for pass_name, stats in passes.items():
        values = stats["values"]
        output[f"{pass_name}_mean"] = float(values.mean()) if values.size else None
        output["valid_observation_count"] += int(values.size)
        valid_union |= stats["valid"]
        if values.size:
            all_values.append(values)
    combined = np.concatenate(all_values) if all_values else np.array([], dtype="float64")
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
    cached = _read_cached(kind, district, start, end)
    if cached:
        return cached
    try:
        _progress(kind, district, start, end, stage="discovering", granules_discovered=0,
            granules_downloaded=0, granules_processed=0, granules_failed=0)
        paths, source_status, downloaded_count, discovered_count = _discover_and_download(kind, district, first, last, geometry)
        _progress(kind, district, start, end, stage="processing", granules_discovered=discovered_count,
            granules_downloaded=downloaded_count,
            granules_processed=0, granules_failed=0)
        grouped = {}
        failures = []
        processed_modis_tiles = set()
        for path in paths:
            day = _granule_day(kind, path)
            if not day:
                failures.append(path.name)
                continue
            try:
                if kind == "modis":
                    tile = re.search(r"\.h(\d{2})v(\d{2})\.", path.name)
                    tile_id = (day, tile.group(0)) if tile else (day, path.name)
                    if tile_id in processed_modis_tiles:
                        continue
                    processed_modis_tiles.add(tile_id)
                    stat = _modis_granule_stats(path, geometry)
                    bucket = grouped.setdefault(day, {"sum": 0.0, "count": 0, "min": None,
                        "max": None, "district_pixels": 0, "granules": []})
                    bucket["sum"] += stat["sum"]
                    bucket["count"] += stat["count"]
                    bucket["district_pixels"] += stat["district_pixels"]
                    bucket["min"] = stat["min"] if bucket["min"] is None else min(bucket["min"], stat["min"]) if stat["min"] is not None else bucket["min"]
                    bucket["max"] = stat["max"] if bucket["max"] is None else max(bucket["max"], stat["max"]) if stat["max"] is not None else bucket["max"]
                    bucket["granules"].append(path.name)
                else:
                    grouped[day] = {**_read_smap_granule(path, geometry), "granules": [path.name]}
            except Exception as exc:
                LOG.warning("Could not process %s granule %s: %s", kind, path.name, _safe_error(exc))
                failures.append(path.name)
        expected = _expected_modis_dates(first, last) if kind == "modis" else [
            (first + timedelta(days=offset)).isoformat() for offset in range((last-first).days + 1)]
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
                    "granules": item["granules"] if item else []})
            else:
                if not item:
                    observations.append({"date": day, "soil_moisture_m3_m3": None,
                        "am_mean_m3_m3": None, "pm_mean_m3_m3": None,
                        "valid_pixel_count": 0, "district_pixel_count": 0,
                        "valid_observation_count": 0, "spatial_coverage_percentage": 0,
                        "granules": []})
                    continue
                denom = item["district_pixel_count"]
                observations.append({"date": day, "soil_moisture_m3_m3": _round(item["mean"]),
                    "am_mean_m3_m3": _round(item["am_mean"]), "pm_mean_m3_m3": _round(item["pm_mean"]),
                    "valid_pixel_count": item["valid_pixel_count"], "district_pixel_count": denom,
                    "valid_observation_count": item["valid_observation_count"],
                    "spatial_coverage_percentage": round(item["valid_pixel_count"] / denom * 100, 2) if denom else 0,
                    "minimum": _round(item["minimum"]), "maximum": _round(item["maximum"]),
                    "granules": item["granules"]})
        observed = [row for row in observations if row.get("ndvi") is not None] if kind == "modis" else [row for row in observations if row.get("soil_moisture_m3_m3") is not None]
        missing = [row["date"] for row in observations if row not in observed]
        partial_spatial = any(row.get("spatial_coverage_percentage", 0) < 100 for row in observed)
        values_key = "ndvi" if kind == "modis" else "soil_moisture_m3_m3"
        values = [row[values_key] for row in observed]
        mean = float(np.mean(values)) if values else None
        meta = PRODUCTS[kind]
        warnings = []
        if missing:
            warnings.append("Temporal coverage is incomplete; missing dates are unavailable and were not filled or interpolated.")
        if partial_spatial:
            warnings.append("Spatial coverage is incomplete after district masking and product quality screening.")
        if kind == "modis":
            warnings.append("MOD13Q1 is a 16-day vegetation-index composite; dates are composite start dates, not daily observations.")
        else:
            warnings.append("SMAP measures near-surface soil moisture and does not represent root-zone moisture or total crop water availability.")
        summary = {"data_status": "available" if observed else "unavailable",
            "partial_success": bool(observed and (missing or partial_spatial)),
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
            "quality_filtering": ("Shared strict MOD13Q1 DetailedQA filter (valid raw range -2000..10000, fill -3000; MODLAND good, usefulness <=1, adjacent/mixed cloud, snow and shadow clear), plus SummaryQA=0; scale factor 0.0001." if kind == "modis" else
                "Shared SMAP retrieval quality/success checks plus NSIDC recommended retrieval_qual_flag values 0 or 8; fill -9999 excluded; valid range 0.02..1.0 m³/m³. AM/PM passes are reported separately and summarized over valid cell observations."),
            "data_status_reason": None if observed else ("No cached granules were found and NASA Earthdata credentials are not configured." if source_status == "unavailable" else "No quality-screened district observations were available."),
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
        if observed:
            path = _summary_path(kind, district, start, end)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(summary, allow_nan=False), encoding="utf-8")
        _progress(kind, district, start, end, stage="complete" if observed and not missing else "partial_success" if observed else "failed",
            granules_discovered=discovered_count, granules_downloaded=downloaded_count,
            granules_processed=len(paths)-len(failures), granules_failed=len(failures),
            data_status=summary["data_status"], error=summary["data_status_reason"])
        return summary
    except Exception as exc:
        reason = _safe_error(exc)
        _progress(kind, district, start, end, stage="failed", error=reason)
        return unavailable(kind, district, start, end, reason)


def run_queued_process(kind: str, district: str, start: str, end: str, geometry):
    process_district(kind, district, start, end, geometry)


def status():
    return {kind: {"product": meta["short_name"], "version": meta["version"],
        "provider": meta["provider"], "configured": bool(os.getenv("EARTHDATA_TOKEN") or
            (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD"))),
        "access_method": "Earthdata authentication + CMR discovery + authenticated granule download + local district QA extraction"}
        for kind, meta in PRODUCTS.items()}
