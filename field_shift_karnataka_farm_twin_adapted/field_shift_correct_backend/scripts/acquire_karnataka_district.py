"""Acquire Field Shift NASA data for any user-selected Karnataka district.

Examples:
  python scripts/acquire_karnataka_district.py --list-districts
  python scripts/acquire_karnataka_district.py --district Dharwad --start 2026-06-01 --end 2026-10-31
  python scripts/acquire_karnataka_district.py --district Mysuru --start 2026-06-01 --end 2026-10-31 --skip-earthdata

Downloads district boundaries dynamically from NIC admin2024 district layer.
NASA POWER is sampled at representative points inside the selected district.
Earthdata granule discovery uses selected district bounding box; raw data need QA and clipping.
"""
from pathlib import Path
import argparse, json, time, csv, sys, requests
from shapely.geometry import shape, mapping, Point, box
from shapely.prepared import prep
from shapely.ops import unary_union
from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from nasa.power import fetch_daily
from nasa.earthdata import authenticate, search_product, download_granules

SERVICE="https://webgis1.nic.in/nicstreet/rest/services/admin2024/MapServer/10/query"
DATA=ROOT/"data"; OUT=ROOT/"outputs"
DATA.mkdir(exist_ok=True); OUT.mkdir(exist_ok=True)

def fetch_all_karnataka_districts():
    params={
      "where":"stname='Karnataka'",
      "outFields":"dtname,stname,dist_lgd,state_lgd,dtcode11,year_stat,remarks",
      "returnGeometry":"true","outSR":"4326","f":"geojson"
    }
    r=requests.get(SERVICE,params=params,timeout=120); r.raise_for_status()
    payload=r.json()
    features=payload.get("features",[])
    if not features:
        raise RuntimeError("NIC GIS service returned no Karnataka district polygons. Inspect service status/field names.")
    # Normalize names and keep one feature per district name (dissolve multipart if multiple features).
    grouped={}
    for feat in features:
        props=feat.get("properties",{})
        name=(props.get("dtname") or props.get("DTNAME") or "").strip()
        state=(props.get("stname") or props.get("STNAME") or "").strip()
        if name and state.lower()=="karnataka":
            grouped.setdefault(name,[]).append(feat)
    if not grouped:
        raise RuntimeError("No features matched stname='Karnataka'; inspect returned property names.")
    out_features=[]
    for name, items in sorted(grouped.items()):
        geom=unary_union([shape(x["geometry"]) for x in items])
        if not geom.is_valid: geom=geom.buffer(0)
        out_features.append({"type":"Feature","properties":{
            "district":name,"state":"Karnataka",
            "dist_lgd":items[0].get("properties",{}).get("dist_lgd"),
            "source":"NIC admin2024 MapServer layer 10"
        },"geometry":mapping(geom)})
    fc={"type":"FeatureCollection","name":"Karnataka_districts","features":out_features}
    path=DATA/"karnataka_districts.geojson"
    path.write_text(json.dumps(fc),encoding="utf-8")
    return out_features,path

def select_district(features,name):
    matches=[f for f in features if f["properties"]["district"].casefold()==name.casefold()]
    if not matches:
        choices=", ".join(f["properties"]["district"] for f in features)
        raise ValueError(f"District '{name}' not found. Available district names: {choices}")
    geom=shape(matches[0]["geometry"])
    if geom.is_empty or not geom.is_valid: geom=geom.buffer(0)
    return matches[0]["properties"]["district"],geom

def interior_points(poly,spacing=0.5):
    minx,miny,maxx,maxy=poly.bounds
    prepared=prep(poly)
    pts=[]
    x=minx
    while x<maxx:
        y=miny
        while y<maxy:
            cell=box(x,y,min(x+spacing,maxx),min(y+spacing,maxy)).intersection(poly)
            if not cell.is_empty and cell.area>0:
                p=cell.representative_point()
                if prepared.contains(p): pts.append((round(p.y,5),round(p.x,5)))
            y+=spacing
        x+=spacing
    # Deduplicate to avoid repeated calls for same approximate 0.5-degree POWER grid cell.
    unique={}
    for lat,lon in pts:
        unique.setdefault((round(lat*2)/2,round(lon*2)/2),(lat,lon))
    return list(unique.values())

def acquire_power(points,start,end,district):
    rows=[]
    for idx,(lat,lon) in enumerate(points,1):
        payload=fetch_daily(lat,lon,start,end,
          parameters=["T2M","T2M_MAX","T2M_MIN","PRECTOTCORR","RH2M","WS2M","ALLSKY_SFC_SW_DWN"],
          community="AG")
        params=payload["properties"]["parameter"]
        for day in sorted(params.get("T2M",{})):
            row={"district":district,"sample_id":idx,"latitude":lat,"longitude":lon,"date":day}
            for key,vals in params.items(): row[key]=vals.get(day)
            rows.append(row)
        time.sleep(0.3)
    path=OUT/f"{district.lower().replace(' ','_')}_nasa_power_daily.csv"
    if rows:
        with path.open("w",newline="",encoding="utf-8") as f:
            w=csv.DictWriter(f,fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    return {"sample_points":len(points),"daily_rows":len(rows),"csv":str(path)}

def acquire_earthdata(poly,start,end,district,product_keys):
    subset_only={"smap","gpm","gpm_early","gpm_late","modis","ecostress_lst","ecostress_et","srtm"}
    if any(key not in subset_only for key in product_keys): authenticate()
    bbox=poly.bounds
    registry=json.loads((DATA/"earthdata_products.json").read_text())["products"]
    results={}
    for key in product_keys:
        p=registry[key]
        print(f"\n[{key}] {p['short_name']} v{p['version']}")
        granules=search_product(p["short_name"],p["version"],bbox,(start,end),count=2000)
        compact=[]
        for g in granules:
            compact.append({"producer_granule_id":g.get("producer_granule_id"),
                            "concept_id":g.get("concept_id"),"time_start":g.get("time_start"),
                            "time_end":g.get("time_end"),"granule_size":g.get("granule_size")})
        meta=OUT/f"{district.lower().replace(' ','_')}_{key}_granules.json"
        meta.write_text(json.dumps(compact,indent=2),encoding="utf-8")
        folder=ROOT/"downloads"/district.lower().replace(" ","_")/key
        if key in {"smap","gpm","gpm_early","gpm_late","modis","ecostress_lst","ecostress_et","srtm"}:
            results[key]={"granules_found":len(granules),"downloaded_files":0,
                          "status":"spatial_subset_required","metadata":str(meta)}
            continue
        saved=download_granules(granules,folder) if granules else []
        results[key]={"granules_found":len(granules),"downloaded_files":len(saved),
                      "metadata":str(meta),"download_dir":str(folder)}
    return results

def main():
    load_dotenv(ROOT/".env")
    parser=argparse.ArgumentParser()
    parser.add_argument("--district")
    parser.add_argument("--start",default="2026-06-01")
    parser.add_argument("--end",default="2026-10-31")
    parser.add_argument("--list-districts",action="store_true")
    parser.add_argument("--skip-earthdata",action="store_true")
    parser.add_argument("--products",default="smap,gpm_late,gpm,modis,ecostress_lst,ecostress_et")
    args=parser.parse_args()
    features,boundary_path=fetch_all_karnataka_districts()
    if args.list_districts or not args.district:
        print("Karnataka districts from government GIS boundary service:")
        for f in features: print("-",f["properties"]["district"])
        if not args.district: return
    if args.start>args.end: raise ValueError("start date must be <= end date")
    district,geom=select_district(features,args.district)
    selected={"type":"FeatureCollection","features":[next(f for f in features if f["properties"]["district"]==district)]}
    selected_path=DATA/f"{district.lower().replace(' ','_')}_boundary.geojson"
    selected_path.write_text(json.dumps(selected),encoding="utf-8")
    pts=interior_points(geom)
    print(f"Selected {district}; boundary={selected_path}; bbox={geom.bounds}")
    print("POWER points:",pts)
    power=acquire_power(pts,args.start,args.end,district)
    earth={}
    if not args.skip_earthdata:
        earth=acquire_earthdata(geom,args.start,args.end,district,[x.strip() for x in args.products.split(",") if x.strip()])
    report={"state":"Karnataka","district":district,"period":{"start":args.start,"end":args.end},
            "state_district_boundary_file":str(boundary_path),"selected_boundary_file":str(selected_path),
            "bbox":geom.bounds,"power":power,"earthdata":earth,
            "note":"Raw Earthdata granules require product-specific QA, extraction and clipping to selected district polygon."}
    report_path=OUT/f"{district.lower().replace(' ','_')}_acquisition_report.json"
    report_path.write_text(json.dumps(report,indent=2),encoding="utf-8")
    print(json.dumps(report,indent=2))

if __name__=="__main__": main()
