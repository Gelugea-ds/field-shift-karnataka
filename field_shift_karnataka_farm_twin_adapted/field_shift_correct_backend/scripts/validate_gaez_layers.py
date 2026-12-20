"""Validate crop-specific GAEZ raster inputs before enabling them in recommendations."""
import json, sys
from pathlib import Path
import rasterio
ROOT=Path(__file__).resolve().parents[1]
config=ROOT/"data/gaez_layers.json"
layers=json.loads(config.read_text(encoding="utf-8"))
manifest_path=ROOT/"data/gaez_metadata.json"
manifest=json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
required=["provider","gaez_version","crop","land_utilization_type","water_regime","input_level",
          "climate_period_or_scenario","units","source_url"]
report={}
for crop,path in layers.items():
    if crop.startswith("_"): continue
    if not path:
        report[crop]={"status":"NOT_CONFIGURED"}; continue
    p=Path(path)
    if not p.exists():
        report[crop]={"status":"FAIL","error":"Raster file does not exist"}; continue
    try:
        with rasterio.open(p) as ds:
            md=manifest.get(crop,{})
            missing=[k for k in required if not md.get(k)]
            checks={"crs_present":ds.crs is not None,"one_or_more_bands":ds.count>=1,
                    "dimensions_nonzero":ds.width>0 and ds.height>0,
                    "metadata_fields_missing":missing,"raster":str(p),
                    "crs":str(ds.crs),"bounds":list(ds.bounds),"nodata":ds.nodata}
            report[crop]={"status":"PASS" if checks["crs_present"] and not missing else "INCOMPLETE",
                          "checks":checks}
    except Exception as e: report[crop]={"status":"FAIL","error":str(e)}
out=ROOT/"outputs"/"gaez_validation_report.json"; out.parent.mkdir(exist_ok=True)
out.write_text(json.dumps(report,indent=2),encoding="utf-8")
print(json.dumps(report,indent=2))
