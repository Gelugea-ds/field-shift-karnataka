"""Dharwad district acquisition workflow for 2026-06-01 through 2026-10-31.

Downloads a government-GIS district boundary, samples NASA POWER at interior
0.5-degree grid points, discovers/downloads Earthdata granules by AOI bbox.
Raw granules still require product-specific science-variable extraction and QA.
"""
from pathlib import Path
from datetime import date
import json, time, csv, sys, requests
from shapely.geometry import shape, mapping, Point, box
from shapely.prepared import prep
from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from nasa.power import fetch_daily, summarize_daily
from nasa.earthdata import search_product, download_granules

CFG=json.loads((ROOT/"data/study_area_dharwad.json").read_text())
START=CFG["study_period"]["start"]
END=CFG["study_period"]["end"]
OUT=ROOT/"outputs"; OUT.mkdir(exist_ok=True)
DATA=ROOT/"data"; DATA.mkdir(exist_ok=True)

def fetch_boundary():
    service=CFG["boundary_source"]["service"]
    layer=CFG["boundary_source"]["layer_id"]
    url=f"{service}/{layer}/query"
    params={"where":"dtname='Dharwad'","outFields":"*","returnGeometry":"true",
            "outSR":"4326","f":"geojson"}
    r=requests.get(url,params=params,timeout=90); r.raise_for_status()
    geo=r.json()
    features=geo.get("features",[])
    if not features:
        raise RuntimeError("Government GIS query returned no Dharwad polygon. Check service/layer/field; do not substitute a city point.")
    # Merge multiple returned pieces if service returns more than one feature.
    from shapely.ops import unary_union
    geom=unary_union([shape(f["geometry"]) for f in features])
    if geom.is_empty or not geom.is_valid:
        geom=geom.buffer(0)
    if geom.is_empty:
        raise RuntimeError("Dharwad district boundary geometry is empty/invalid after repair")
    feature={"type":"Feature","properties":{"district":"Dharwad","state":"Karnataka",
             "source":"NIC government GIS admin2024 MapServer","retrieved_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime())},
             "geometry":mapping(geom)}
    fc={"type":"FeatureCollection","features":[feature]}
    path=DATA/"dharwad_district_boundary.geojson"
    path.write_text(json.dumps(fc),encoding="utf-8")
    return geom, path

def interior_power_points(poly, spacing=0.5):
    """One representative point per coarse 0.5-degree grid cell intersecting the district."""
    minx,miny,maxx,maxy=poly.bounds
    prepared=prep(poly)
    points=[]
    x=minx
    while x<=maxx:
        y=miny
        while y<=maxy:
            cell=box(x,y,x+spacing,y+spacing).intersection(poly)
            if not cell.is_empty and cell.area>0:
                p=cell.representative_point()
                if prepared.contains(p):
                    points.append((round(p.y,5),round(p.x,5)))
            y+=spacing
        x+=spacing
    # Deduplicate by approximate POWER grid cell coordinate to avoid repeated requests.
    unique={}
    for lat,lon in points:
        key=(round(lat*2)/2,round(lon*2)/2)
        unique.setdefault(key,(lat,lon))
    return list(unique.values())

def acquire_power(points):
    rows=[]
    for idx,(lat,lon) in enumerate(points,1):
        payload=fetch_daily(lat,lon,START,END,
            parameters=["T2M","T2M_MAX","T2M_MIN","PRECTOTCORR","RH2M","WS2M","ALLSKY_SFC_SW_DWN"],
            community="AG")
        params=payload["properties"]["parameter"]
        dates=sorted(params.get("T2M",{}))
        for day in dates:
            row={"sample_id":idx,"latitude":lat,"longitude":lon,"date":day}
            for key,vals in params.items():
                row[key]=vals.get(day)
            rows.append(row)
        time.sleep(0.3)
    path=OUT/"dharwad_nasa_power_daily.csv"
    if rows:
        with path.open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    return {"sample_points":len(points),"daily_rows":len(rows),"csv":str(path)}

def acquire_earthdata(poly):
    minx,miny,maxx,maxy=poly.bounds
    bbox=(minx,miny,maxx,maxy)
    products=json.loads((DATA/"earthdata_products.json").read_text())["products"]
    results={}
    for key in ["smap","gpm_late","gpm","modis","ecostress_lst","ecostress_et"]:
        p=products[key]
        print(f"\n[{key}] {p['short_name']} v{p['version']}")
        granules=search_product(p["short_name"],p["version"],bbox,(START,END),count=2000)
        results[key]={"granules_found":len(granules)}
        meta=OUT/f"dharwad_{key}_granule_metadata.json"
        # Save compact metadata even if no files are downloaded.
        compact=[]
        for g in granules:
            try:
                compact.append({"producer_granule_id":g.get("producer_granule_id"),
                                "concept_id":g.get("concept_id"),
                                "time_start":g.get("time_start"),
                                "time_end":g.get("time_end"),
                                "granule_size":g.get("granule_size")})
            except Exception:
                compact.append({"granule":str(g)})
        meta.write_text(json.dumps(compact,indent=2),encoding="utf-8")
        if key in {"smap","gpm","gpm_early","gpm_late","modis","ecostress_lst","ecostress_et","srtm"}:
            results[key]["downloaded_files"]=0
            results[key]["status"]="spatial_subset_required"
            continue
        if granules:
            saved=download_granules(granules,ROOT/"downloads"/key)
            results[key]["downloaded_files"]=len(saved)
            results[key]["download_dir"]=str(ROOT/"downloads"/key)
        else:
            results[key]["downloaded_files"]=0
    (OUT/"dharwad_earthdata_acquisition.json").write_text(json.dumps(results,indent=2),encoding="utf-8")
    return results

def main():
    load_dotenv(ROOT/".env")
    geom,boundary_path=fetch_boundary()
    print("Boundary:",boundary_path,"bbox:",geom.bounds,"area_deg2:",geom.area)
    pts=interior_power_points(geom)
    print("NASA POWER district sampling points:",pts)
    power=acquire_power(pts)
    print("NASA POWER saved:",power)
    earthdata=acquire_earthdata(geom)
    report={"district":"Dharwad","period":{"start":START,"end":END},
            "boundary_geojson":str(boundary_path),"boundary_bbox":geom.bounds,
            "power":power,"earthdata":earthdata,
            "next_step":"Run product-specific QA/processing; raw downloads are not yet analysis-ready."}
    (OUT/"dharwad_acquisition_report.json").write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__": main()
