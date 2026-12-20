"""Download selected NASA products for a user-specified Karnataka AOI and date interval.
This retrieves source granules; it does not perform science-variable QA/processing.
"""
import argparse, json, sys, os
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from dotenv import load_dotenv
from nasa.earthdata import authenticate, search_product, download_granules
PRODUCTS=json.loads((Path(__file__).resolve().parents[1]/"data/earthdata_products.json").read_text())["products"]
SUBSET_ONLY={"smap","gpm","gpm_early","gpm_late","modis","ecostress_lst","ecostress_et","srtm"}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--west",type=float,required=True); p.add_argument("--south",type=float,required=True)
    p.add_argument("--east",type=float,required=True); p.add_argument("--north",type=float,required=True)
    p.add_argument("--start",required=True); p.add_argument("--end",required=True)
    p.add_argument("--products",default="smap,gpm,modis,ecostress_lst,ecostress_et")
    p.add_argument("--limit",type=int,default=10)
    p.add_argument("--download-dir",default=os.getenv("FIELD_SHIFT_DOWNLOAD_DIR","downloads"))
    args=p.parse_args()
    load_dotenv()
    requested=[key.strip() for key in args.products.split(",")]
    if any(key not in SUBSET_ONLY for key in requested): authenticate()
    bbox=(args.west,args.south,args.east,args.north)
    run_manifest={"bbox":bbox,"temporal":{"start":args.start,"end":args.end},
                  "requested_at_utc":datetime.now(timezone.utc).isoformat(),"products":[]}
    for key in requested:
        if key not in PRODUCTS: raise ValueError(f"Unknown product {key}")
        item=PRODUCTS[key]
        print(f"Searching {key}: {item['short_name']} v{item['version']}")
        granules=search_product(item["short_name"],item["version"],bbox,(args.start,args.end),args.limit)
        selected_key=key
        print(f"Found {len(granules)} granules")
        if key in SUBSET_ONLY:
            print("Skipped raw granule download; use the product-specific spatial-subset workflow.")
            run_manifest["products"].append({"requested_key":key,"selected_key":selected_key,
                "short_name":item["short_name"],"version":item["version"],
                "granules_found":len(granules),"downloaded_files":0,
                "status":"spatial_subset_required"})
            continue
        if granules:
            saved=download_granules(granules,str(Path(args.download_dir)/selected_key))
            print("Downloaded:",[str(x) for x in saved])
            granule_ids=[getattr(g,"concept_id",None) or getattr(g,"id",None) for g in granules]
            run_manifest["products"].append({"requested_key":key,"selected_key":selected_key,
                "short_name":item["short_name"],"version":item["version"],
                "granule_ids":granule_ids,"files":[str(x) for x in saved]})
        else:
            print("No granules found for this AOI/date range.")
            run_manifest["products"].append({"requested_key":key,"status":"no_granules"})
    manifest=Path(args.download_dir)/"download_manifest.json"
    manifest.parent.mkdir(parents=True,exist_ok=True)
    manifest.write_text(json.dumps(run_manifest,indent=2,default=str),encoding="utf-8")
    print("Manifest:",manifest)
if __name__=="__main__": main()
