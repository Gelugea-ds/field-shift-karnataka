"""Acquire, normalize and validate the KSRSAC/K-GIS current Karnataka districts."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import re
import time
import zipfile
from pathlib import Path

import requests
from shapely.geometry import mapping, shape
from shapely.ops import unary_union
from shapely.validation import explain_validity

ROOT = Path(__file__).resolve().parents[1]
URL = "https://kgis.ksrsac.in/kgisdocuments/PDF_KML_SHP/District/Shapefiles/District.zip"
EXPECTED = json.loads((ROOT / "data/districts.json").read_text(encoding="utf-8"))["districts"]
CACHE = ROOT / "downloads/boundary_source/ksrsac_district.zip"
OUTPUT = ROOT / "data/karnataka_districts.geojson"
PROVENANCE = ROOT / "data/karnataka_districts_provenance.json"
ALIASES = {
    "bagalkot":"Bagalkote","bellary":"Ballari","belgaum":"Belagavi",
    "bangaloreurban":"Bengaluru Urban","bengaluruurban":"Bengaluru Urban",
    "bangalorerural":"Bengaluru Rural","bengalururural":"Bengaluru Rural",
    "bangaloresouth":"Ramanagara","bengalurusouth":"Ramanagara",
    "chamarajanagara":"Chamarajanagar","dakshinkannada":"Dakshina Kannada",
    "bijapur":"Vijayapura","chikballapur":"Chikkaballapura",
    "chikmagalur":"Chikkamagaluru","davangere":"Davanagere",
    "gulbarga":"Kalaburagi","kalaburgi":"Kalaburagi","shimoga":"Shivamogga",
    "mysore":"Mysuru","tumkur":"Tumakuru","yadgiri":"Yadgir","kolara":"Kolar",
}


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", str(value).casefold())


def canonical(value):
    key=normalize(value)
    if key in ALIASES:
        return ALIASES[key]
    return next((district for district in EXPECTED if normalize(district)==key),None)


def fetch_archive():
    CACHE.parent.mkdir(parents=True,exist_ok=True)
    if CACHE.exists() and zipfile.is_zipfile(CACHE):
        return
    last_error=None
    for attempt in range(3):
        try:
            with requests.get(URL,timeout=(10,90),stream=True) as response:
                response.raise_for_status()
                temp=CACHE.with_suffix(".part")
                with temp.open("wb") as output:
                    for chunk in response.iter_content(1024*1024):
                        if chunk: output.write(chunk)
                if not zipfile.is_zipfile(temp):
                    temp.unlink(missing_ok=True)
                    raise RuntimeError("KSRSAC response was not a valid shapefile ZIP")
                temp.replace(CACHE)
                return
        except (requests.RequestException,OSError,RuntimeError) as exc:
            last_error=exc
            if attempt<2: time.sleep(.5*(2**attempt))
    raise RuntimeError(f"Could not download KSRSAC/K-GIS district shapefile: {last_error}") from last_error


def read_source():
    import fiona
    with fiona.open("zip://"+str(CACHE.resolve())) as source:
        crs=source.crs_wkt or source.crs
        if not crs: raise RuntimeError("KSRSAC shapefile has no CRS metadata")
        return crs,[{"properties":dict(feature["properties"]),
                     "geometry":feature["geometry"]} for feature in source]


def validate_and_normalize(source_crs, source_features):
    import rasterio.warp
    grouped={}
    for feature in source_features:
        props=feature["properties"]
        raw_name=props.get("KGISDist_1") or props.get("dtname") or props.get("district")
        district=canonical(raw_name) if raw_name else None
        if district is None: raise RuntimeError(f"Unrecognized Karnataka district name {raw_name!r}")
        geom=feature.get("geometry")
        if not geom: raise RuntimeError(f"Missing polygon for {district}")
        grouped.setdefault(district,[]).append(geom)
    missing=sorted(set(EXPECTED)-set(grouped))
    extra=sorted(set(grouped)-set(EXPECTED))
    if missing or extra or len(grouped)!=31:
        raise RuntimeError(f"District inventory mismatch: found={len(grouped)}, missing={missing}, extra={extra}")

    features=[]; geometries=[]
    for district in EXPECTED:
        converted=[rasterio.warp.transform_geom(source_crs,"EPSG:4326",geom) for geom in grouped[district]]
        geometry=unary_union([shape(item) for item in converted])
        if geometry.is_empty or not geometry.is_valid or geometry.geom_type not in {"Polygon","MultiPolygon"}:
            raise RuntimeError(f"Invalid {district} geometry: {explain_validity(geometry)}")
        west,south,east,north=geometry.bounds
        if not (72<=west<east<=80 and 10<=south<north<=20):
            raise RuntimeError(f"District outside Karnataka plausibility bounds: {district} {geometry.bounds}")
        geometries.append((district,geometry))
        features.append({"type":"Feature","properties":{"district":district,"source_name":
            next((item["properties"].get("KGISDist_1") for item in source_features
                  if canonical(item["properties"].get("KGISDist_1",""))==district),district),
            "state":"Karnataka","source":"KSRSAC/K-GIS District Boundaries"},
            "geometry":mapping(geometry)})
    for index,(left_name,left) in enumerate(geometries):
        for right_name,right in geometries[index+1:]:
            if left.intersects(right) and left.intersection(right).area>1e-8:
                raise RuntimeError(f"District polygons overlap: {left_name} and {right_name}")
    return {"type":"FeatureCollection","name":"Karnataka current districts — KSRSAC/K-GIS",
            "features":features}


def main():
    fetch_archive()
    source_crs,source_features=read_source()
    result=validate_and_normalize(source_crs,source_features)
    metadata={"source":"Karnataka State Remote Sensing Applications Centre (KSRSAC), K-GIS portal",
        "source_page":"https://kgis.ksrsac.in/kgis/downloads.aspx","source_url":URL,
        "portal_version":"KSRSAC/KGIS/GoK-1.0","portal_last_updated":"2026-04-21",
        "source_crs":str(source_crs),"output_crs":"EPSG:4326",
        "retrieved_utc":datetime.now(timezone.utc).isoformat(),
        "district_count":len(result["features"]),
        "district_names":[feature["properties"]["district"] for feature in result["features"]],
        "vijayanagara_included":any(f["properties"]["district"]=="Vijayanagara" for f in result["features"]),
        "validation":"31 unique current inventory names; valid Polygon/MultiPolygon topology; WGS84 Karnataka bounds; pairwise no-area-overlap check",
        "terms":"KSRSAC portal says these are representational data requiring accuracy validation, not for legal use, and not for commercial use. Obtain authorization and revalidate before broader/public/commercial deployment.",
        "source_archive_sha256":__import__("hashlib").sha256(CACHE.read_bytes()).hexdigest()}
    OUTPUT.write_text(json.dumps(result,separators=(",",":")),encoding="utf-8")
    PROVENANCE.write_text(json.dumps(metadata,indent=2),encoding="utf-8")
    print(json.dumps({"geojson":str(OUTPUT),"provenance":str(PROVENANCE),
                      "geojson_bytes":OUTPUT.stat().st_size,**metadata},indent=2))


if __name__=="__main__": main()
