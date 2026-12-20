"""Bounded NASA SRTMGL1 acquisition and clipping for one Karnataka district."""
import json, os, re, time, zipfile
from pathlib import Path
from urllib.parse import urlsplit

import requests

CMR = "https://cmr.earthdata.nasa.gov/search/granules.json"
COLLECTION_ID = "C2763266360-LPCLOUD"
SHORT_NAME = "SRTMGL1"
VERSION = "003"


def _cache_root():
    return Path(os.getenv("FIELD_SHIFT_CACHE_DIR") or Path(__file__).resolve().parents[1] / ".cache") / "srtm"


def _valid_tile(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 1024:
        return False
    try:
        with zipfile.ZipFile(path) as archive:
            hgt = next((name for name in archive.namelist() if name.casefold().endswith(".hgt")), None)
            if not hgt:
                return False
            import rasterio
            with rasterio.open(f"zip://{path.resolve().as_posix()}!{hgt}") as ds:
                return ds.width >= 3600 and ds.height >= 3600 and ds.crs is not None
    except Exception:
        return False


def _download_tile(url: str, destination: Path, session) -> bool:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if _valid_tile(destination):
        return False
    # Keep .zip as the final suffix: GDAL's /vsizip reader requires it when
    # validating the HGT payload inside the temporary file.
    partial = destination.with_name(destination.stem + ".part" + destination.suffix)
    with session.get(url, stream=True, timeout=(20, 180)) as response:
        response.raise_for_status()
        with partial.open("wb") as output:
            for chunk in response.iter_content(1024 * 1024):
                if chunk:
                    output.write(chunk)
    if not _valid_tile(partial):
        raise ValueError(f"Downloaded SRTM tile failed ZIP/HGT/GeoTIFF validation: {destination.name}")
    os.replace(partial, destination)
    return True


def acquire_district_dem(district: str, geometry, cache_root=None) -> dict:
    """Download only 1-degree SRTM tiles intersecting a district and clip its DEM.

    NASA Earthdata authentication is required. Existing valid tiles and a valid
    district output are reused. No global mosaic or automatic cleanup is done.
    """
    from rasterio.merge import merge
    from rasterio.mask import mask
    import rasterio
    from shapely.geometry import mapping
    from nasa.earthdata import authenticate

    geom = geometry if hasattr(geometry, "bounds") else __import__("shapely.geometry", fromlist=["shape"]).shape(geometry)
    if geom.is_empty or not geom.is_valid:
        raise ValueError("District geometry is empty or invalid")
    root = Path(cache_root) if cache_root else _cache_root()
    tiles_dir = root / "tiles"
    output_dir = root / "processed"
    slug = re.sub(r"[^a-z0-9]+", "_", district.casefold()).strip("_")
    output = output_dir / f"{slug}_SRTMGL1_V003.tif"
    if output.is_file():
        try:
            with rasterio.open(output) as ds:
                if ds.count == 1 and ds.crs and ds.width and ds.height:
                    return {"status": "cached", "output": str(output), "tiles_downloaded": 0,
                        "tiles_used": int(ds.tags().get("source_tile_count", 0)), "collection_id": COLLECTION_ID}
        except Exception:
            pass
    west, south, east, north = geom.bounds
    response = requests.get(CMR, params={"short_name": SHORT_NAME, "version": VERSION,
        "bounding_box": f"{west},{south},{east},{north}", "page_size": 200}, timeout=45)
    response.raise_for_status()
    records = response.json().get("feed", {}).get("entry", [])
    selected = []
    for record in records:
        links = [item.get("href") for item in record.get("links", [])
            if "data#" in item.get("rel", "") and urlsplit(item.get("href", "")).path.casefold().endswith(".hgt.zip")]
        if links:
            selected.append((record.get("id"), record.get("title"), links[0]))
    if not selected:
        return {"status": "unavailable", "output": None, "tiles_downloaded": 0,
            "tiles_used": 0, "collection_id": COLLECTION_ID, "reason": "CMR found no intersecting SRTMGL1 V003 tiles."}
    auth = authenticate()
    tile_paths = []
    downloaded = 0
    for concept_id, title, url in selected:
        filename = Path(urlsplit(url).path).name
        target = tiles_dir / filename
        downloaded += int(_download_tile(url, target, auth.get_session()))
        tile_paths.append(target)
    sources = []
    try:
        for path in tile_paths:
            with zipfile.ZipFile(path) as archive:
                hgt_name = next(n for n in archive.namelist() if n.casefold().endswith(".hgt"))
            sources.append(rasterio.open(f"zip://{path.resolve().as_posix()}!{hgt_name}"))
        mosaic, transform = merge(sources)
        profile = sources[0].profile.copy()
        profile.update(driver="GTiff", height=mosaic.shape[1], width=mosaic.shape[2],
            transform=transform, count=1, dtype="int16", nodata=-32768,
            compress="deflate", tiled=True, blockxsize=256, blockysize=256)
        temporary = output.with_suffix(".tmp.tif")
        temporary.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.io.MemoryFile() as mem:
            with mem.open(**profile) as ds:
                ds.write(mosaic)
                clipped, clipped_transform = mask(ds, [mapping(geom)], crop=True, nodata=-32768)
                profile.update(height=clipped.shape[1], width=clipped.shape[2], transform=clipped_transform)
        with rasterio.open(temporary, "w", **profile) as dst:
            dst.write(clipped.astype("int16"))
            dst.update_tags(source="NASA SRTMGL1 V003", collection_id=COLLECTION_ID,
                provider="LP DAAC", spatial_resolution="1 arc-second (~30 m)",
                source_tile_count=str(len(tile_paths)), district=district,
                source_status="live" if downloaded else "cached")
        if output.exists():
            output = output.with_name(f"{output.stem}_{int(time.time())}.tif")
            temporary.replace(output)
        else:
            temporary.replace(output)
    finally:
        for source in sources:
            source.close()
    with rasterio.open(output) as ds:
        if ds.count != 1 or ds.crs is None or ds.width < 1 or ds.height < 1:
            raise ValueError("Processed district SRTM GeoTIFF failed validation")
    return {"status": "live" if downloaded else "cached", "output": str(output),
        "tiles_downloaded": downloaded, "tiles_used": len(tile_paths),
        "collection_id": COLLECTION_ID, "spatial_resolution": "1 arc-second (~30 m)",
        "bounds": list(geom.bounds)}

def download_srtm(bbox, output="downloads/karnataka_srtm.tif", api_key=None):
    key = api_key or os.getenv("OPENTOPOGRAPHY_API_KEY")
    if not key:
        raise RuntimeError("Set OPENTOPOGRAPHY_API_KEY. This SRTM download uses OpenTopography.")
    west, south, east, north = bbox
    url = "https://portal.opentopography.org/API/globaldem"
    params = {"demtype":"SRTMGL1","south":south,"north":north,"west":west,
              "east":east,"outputFormat":"GTiff","API_Key":key}
    r = requests.get(url, params=params, timeout=180)
    r.raise_for_status()
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_bytes(r.content)
    return output
