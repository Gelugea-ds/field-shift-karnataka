"""Structural inventory and validation checklist for Dharwad raw downloads.
This is intentionally a gate report; it does not certify science data QA.
"""
from pathlib import Path
import json, time
ROOT=Path(__file__).resolve().parents[1]
required=["smap","gpm_late","gpm","modis","ecostress_lst","ecostress_et"]
report={"district":"Dharwad","period":"2026-06-01/2026-10-31",
        "checked_at_utc":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),
        "products":{}}
for key in required:
    folder=ROOT/"downloads"/key
    files=[p for p in folder.rglob("*") if p.is_file()] if folder.exists() else []
    report["products"][key]={"raw_file_count":len(files),
        "raw_files":[str(p.relative_to(ROOT)) for p in files[:100]],
        "raw_data_downloaded":bool(files),
        "science_QA":"NOT VERIFIED - product-specific parser/quality mask still required"}
boundary=ROOT/"data/dharwad_district_boundary.geojson"
report["boundary"]={"exists":boundary.exists(),"validated_geometry":"Run acquisition script; verify geometry against Survey of India map and current district administration boundary."}
power=ROOT/"outputs/dharwad_nasa_power_daily.csv"
report["nasa_power"]={"csv_exists":power.exists(),"live_api":"Run acquisition script to confirm; no success is pre-assumed."}
report["gaez"]={"raster_configured":bool(__import__("os").getenv("GAEZ_SUITABILITY_RASTER")),
                "validation":"Manual required: GAEZ release, crop LUT, rainfed/irrigated regime, input level, climate baseline/scenario, units and CRS."}
report["overall"]="DATA_ACQUISITION_AND_QA_NOT_CERTIFIED"
out=ROOT/"outputs"/"dharwad_validation_gate_report.json"
out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2))
