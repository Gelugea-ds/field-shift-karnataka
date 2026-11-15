"""Run checks and write a machine-readable verification report.
This script does not claim a check passed unless it actually ran successfully.
"""
import json, os, sys, time
from pathlib import Path
import requests
from dotenv import load_dotenv

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
load_dotenv(ROOT/".env")

report={"checked_at_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),"checks":{}}

def check(name, fn):
    try:
        result=fn()
        report["checks"][name]={"status":"PASS","details":result}
    except Exception as e:
        report["checks"][name]={"status":"FAIL","error":str(e)}

def power_live():
    url="https://power.larc.nasa.gov/api/temporal/daily/point"
    params={"parameters":"T2M,PRECTOTCORR","community":"AG","longitude":75.86,
            "latitude":15.85,"start":"20260101","end":"20260107","format":"JSON"}
    r=requests.get(url,params=params,timeout=60); r.raise_for_status()
    j=r.json()
    p=j["properties"]["parameter"]
    assert p.get("T2M"), "NASA POWER returned no T2M values"
    return {"http_status":r.status_code,"parameters":list(p),"sample_days":len(p["T2M"])}

def cmr_live():
    url="https://cmr.earthdata.nasa.gov/search/collections.json"
    r=requests.get(url,params={"short_name":"SPL3SMP_E","version":"006","page_size":2},timeout=60)
    r.raise_for_status()
    entries=r.json().get("feed",{}).get("entry",[])
    if not entries: raise RuntimeError("No SMAP collection returned by CMR")
    return {"http_status":r.status_code,"collection_count":len(entries),
            "collection_ids":[x.get("id") for x in entries]}

def earthdata_auth():
    import earthaccess
    # This validates stored credentials/configuration without printing secrets.
    ok=earthaccess.login(strategy="environment",persist=False)
    if not ok: raise RuntimeError("Earthdata environment login did not authenticate")
    return {"authenticated":True}

def inventory():
    roots=[ROOT/"downloads",ROOT/"data"]
    files=[]
    for folder in roots:
        if folder.exists():
            files += [str(p.relative_to(ROOT)) for p in folder.rglob("*") if p.is_file() and p.name != ".gitkeep"]
    return {"files_found":len(files),"files":files}

def api_smoke():
    base=os.getenv("FIELD_SHIFT_API","http://127.0.0.1:8000")
    h=requests.get(base+"/health",timeout=10); h.raise_for_status()
    d=requests.get(base+"/data-sources",timeout=10); d.raise_for_status()
    return {"base_url":base,"health":h.json(),"data_sources_http":d.status_code}

check("nasa_power_live_api",power_live)
check("nasa_cmr_collection_discovery",cmr_live)
check("earthdata_authentication",earthdata_auth)
check("downloaded_dataset_inventory",inventory)
check("running_api_smoke_test",api_smoke)

report["overall"]="PASS" if all(v["status"]=="PASS" for v in report["checks"].values()) else "INCOMPLETE_OR_FAILED"
out=ROOT/"outputs"/"verification_report.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
print(f"Report saved to {out}")
if report["overall"]!="PASS": sys.exit(2)
