"""Selective ECOSTRESS tiled LST/ET retrieval and district QA summaries."""
from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import rasterio

from nasa.cmr import search_granules
from nasa.earthdata import authenticate

PRODUCTS = {
    "lst": {"short_name": "ECO_L2T_LSTE", "version": "002", "collection_id": "C2076090826-LPCLOUD",
        "doi": "10.5067/ECOSTRESS/ECO_L2T_LSTE.002", "observation_layer": "_LST.tif",
        "required_layers": {"obs": "_LST.tif", "qc": "_QC.tif", "cloud": "_cloud.tif"},
        "optional_layers": {"water": "_water.tif"}, "units": "degree_C (tiled COG LST is float Kelvin)"},
    "et": {"short_name": "ECO_L3T_JET", "version": "002", "collection_id": "C2076106409-LPCLOUD",
        "doi": "10.5067/ECOSTRESS/ECO_L3T_JET.002", "observation_layer": "_ETdaily.tif",
        "required_layers": {"obs": "_ETdaily.tif", "cloud": "_cloud.tif"},
        "optional_layers": {"water": "_water.tif"}, "units": "mm/day (ECOSTRESS V002 ETdaily product units)"},
}


def _root():
    return Path(os.getenv("FIELD_SHIFT_CACHE_DIR") or Path(__file__).resolve().parents[1] / ".cache") / "ecostress"


def load_summary(kind: str, district: str, start: str, end: str):
    if kind not in PRODUCTS:
        raise ValueError("ECOSTRESS kind must be lst or et")
    slug = re.sub(r"[^a-z0-9]+", "_", district.casefold()).strip("_")
    path = _root() / PRODUCTS[kind]["short_name"] / PRODUCTS[kind]["version"] / "summaries" / f"{slug}_{start}_{end}.json"
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        result["source_status"] = "cached"
        result["cache_status"] = "hit"
        for observation in result.get("observations", []):
            observation["data_status"] = "cached"
        return result
    except (OSError, ValueError):
        return {"data_status": "unavailable", "source_status": "unavailable",
            "cache_status": "miss", "kind": kind, "district": district,
            "start_date": start, "end_date": end, "observations": [],
            "missingness": "No processed ECOSTRESS summary is cached; POST the process endpoint to retrieve selected tiles."}


def _valid_raster(path: Path) -> bool:
    try:
        with rasterio.open(path) as ds:
            return ds.count == 1 and ds.width > 0 and ds.height > 0 and ds.crs is not None
    except Exception:
        return False


def _clip_to_district(source: Path, destination: Path, geometry):
    from rasterio.mask import mask
    from rasterio.warp import transform_geom
    from shapely.geometry import mapping
    if destination.is_file() and _valid_raster(destination):
        return destination, False
    with rasterio.open(source) as ds:
        geom = mapping(geometry) if hasattr(geometry, "geom_type") else geometry
        projected = transform_geom("EPSG:4326", ds.crs, geom, precision=6)
        clipped, transform = mask(ds, [projected], crop=True, nodata=ds.nodata)
        profile = ds.profile.copy()
        profile.update(height=clipped.shape[1], width=clipped.shape[2], transform=transform,
            compress="deflate", tiled=True)
        tags = ds.tags(1)
    temporary = destination.with_name(destination.stem + ".partial" + destination.suffix)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(temporary, "w", **profile) as ds:
        ds.write(clipped)
        ds.update_tags(1, **tags, spatial_subset="district geometry")
    os.replace(temporary, destination)
    return destination, True


def _day(record: dict):
    value = record.get("time_start", "")
    try:
        return date.fromisoformat(value[:10]).isoformat()
    except ValueError:
        return None


def retrieve_district(kind: str, district: str, geometry, start: str, end: str,
        max_granules: int = 40) -> dict:
    """Retrieve selected COG variables for tiles intersecting one district.

    ECOSTRESS tiles are the source's natural ~100 km unit. Only granules
    intersecting this district bbox and dates in the request are considered.
    GET/status calls do not invoke this function; only explicit processing does.
    """
    if kind not in PRODUCTS:
        raise ValueError("ECOSTRESS kind must be lst or et")
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if last < first or (last - first).days > 366:
        raise ValueError("Invalid ECOSTRESS date range; maximum is 367 days")
    if max_granules < 1 or max_granules > 200:
        raise ValueError("max_granules must be between 1 and 200")
    geom = geometry if hasattr(geometry, "bounds") else __import__("shapely.geometry", fromlist=["shape"]).shape(geometry)
    product = PRODUCTS[kind]
    bbox = tuple(float(value) for value in geom.bounds)
    records = search_granules(product["short_name"], product["version"], bbox,
        (start, end), page_size=2000)
    records = [row for row in records if _day(row)]
    records.sort(key=lambda row: (row.get("time_start", ""), row.get("id", "")))
    truncated = len(records) > max_granules
    records = records[:max_granules]
    auth = authenticate()
    session = auth.get_session()
    base = _root() / product["short_name"] / product["version"]
    granule_dir = base / "granules"
    processed_dir = base / "processed" / re.sub(r"[^a-z0-9]+", "_", district.casefold()).strip("_")
    granule_dir.mkdir(parents=True, exist_ok=True)
    observations = []
    downloaded = 0
    failed = []
    from scripts.process_satellite_granules import process_ecostress_jet, process_ecostress_lste
    from processing.raster import zonal_summary
    from shapely.geometry import mapping
    for record in records:
        suffix_map = {**product["required_layers"], **product["optional_layers"]}
        links = {}
        for link in record.get("links", []):
            if "data#" not in link.get("rel", ""):
                continue
            name = Path(urlsplit(link.get("href", "")).path).name
            for layer, suffix in suffix_map.items():
                if name.endswith(suffix):
                    links[layer] = link["href"]
        missing_required = set(product["required_layers"]) - set(links)
        if missing_required:
            failed.append({"granule": record.get("title"), "reason": f"missing required layer links: {sorted(missing_required)}"})
            continue
        paths = {}
        record_downloaded = 0
        try:
            for layer, url in links.items():
                name = Path(urlsplit(url).path).name
                target = granule_dir / name
                if not _valid_raster(target):
                    partial = target.with_name(target.stem + ".partial" + target.suffix)
                    with session.get(url, stream=True, timeout=(20, 180)) as response:
                        response.raise_for_status()
                        with partial.open("wb") as output:
                            for chunk in response.iter_content(1024 * 1024):
                                if chunk:
                                    output.write(chunk)
                    if not _valid_raster(partial):
                        raise ValueError(f"Downloaded {name} is not a georeferenced single-band GeoTIFF")
                    os.replace(partial, target)
                    downloaded += 1
                    record_downloaded += 1
                paths[layer] = target
            if kind == "lst":
                processed = Path(process_ecostress_lste(paths["obs"], paths["qc"],
                    paths.get("cloud"), paths.get("water"), output_dir=processed_dir)["output"])
                units = "degree_C"
            else:
                processed = Path(process_ecostress_jet(paths["obs"], paths.get("cloud"),
                    paths.get("water"), output_dir=processed_dir)["output"])
                with rasterio.open(processed) as ds:
                    units = ds.tags(1).get("units", "unspecified")
            clipped, clipped_new = _clip_to_district(processed,
                processed_dir / f"{processed.stem}_{re.sub(r'[^a-z0-9]+', '_', district.casefold()).strip('_')}_district.tif", geom)
            summary = zonal_summary(str(clipped), mapping(geom))
            observations.append({"date": _day(record), "granule_id": record.get("id"),
                "granule": record.get("title"), "mean": summary.get("mean") if summary and summary.get("count") else None,
                "valid_pixel_count": summary.get("count", 0) if summary else 0,
                "units": units, "data_status": "live" if record_downloaded or clipped_new else "cached",
                "processed_raster": str(clipped)})
        except Exception as exc:
            failed.append({"granule": record.get("title"), "reason": f"{type(exc).__name__}: {exc}"})
    observed_dates = sorted({item["date"] for item in observations})
    result = {"data_status": "available" if observations else "unavailable",
        "source_status": ("live" if downloaded and len(observations) == len(records) else
            "mixed_live_cached" if downloaded and observations else
            "live_unprocessed" if downloaded else "cached" if observations else "unavailable"),
        "district": district, "kind": kind, "product": product["short_name"],
        "version": product["version"], "collection_id": product["collection_id"], "doi": product["doi"],
        "start_date": start, "end_date": end, "observation_dates": observed_dates,
        "observations": observations, "granules_discovered": len(records),
        "granules_truncated": truncated, "granules_downloaded_files": downloaded,
        "granules_failed": failed, "spatial_resolution": "70 m",
        "temporal_resolution": "irregular ISS overpass; no daily continuity is implied",
        "units": product["units"], "missingness": "Only observed acquisition dates are returned; no values are fabricated for other dates."}
    base.mkdir(parents=True, exist_ok=True)
    (base / "summaries").mkdir(exist_ok=True)
    safe_name = re.sub(r"[^a-z0-9]+", "_", district.casefold()).strip("_")
    summary_path = base / "summaries" / f"{safe_name}_{start}_{end}.json"
    summary_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    result["summary_cache"] = str(summary_path)
    return result
