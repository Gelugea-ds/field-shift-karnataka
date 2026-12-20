"""District-wide summaries from preprocessed, QA-screened GeoTIFF layers."""
import os, json
from pathlib import Path
from .raster import zonal_summary

ENV_LAYERS = {
    "smap_soil_moisture": "SMAP_RASTER",
    "gpm_seasonal_rainfall_mm": "GPM_SEASONAL_RAINFALL_RASTER",
    "modis_ndvi": "MODIS_NDVI_RASTER",
    "ecostress_lst_c": "ECOSTRESS_LST_RASTER",
    "srtm_elevation_m": "SRTM_DEM_RASTER",
}

def extract_district_features(geometry_geojson):
    out={}; provenance={}; warnings=[]
    for feature,env_name in ENV_LAYERS.items():
        path=os.getenv(env_name)
        if not path:
            out[feature]=None; continue
        try:
            summary=zonal_summary(path,geometry_geojson)
            out[feature]=summary["mean"] if summary and summary["count"] else None
            if summary: provenance[feature]={"raster_path":path,"zonal_summary":summary}
        except Exception as exc:
            out[feature]=None; warnings.append(f"{feature}: {exc}")
    gaez_path=Path(__file__).resolve().parents[1]/"data/gaez_layers.json"
    gaez_metadata_path=Path(__file__).resolve().parents[1]/"data/gaez_metadata.json"
    gaez_values={}
    if gaez_path.exists():
        try:
            layers=json.loads(gaez_path.read_text(encoding="utf-8"))
            metadata=json.loads(gaez_metadata_path.read_text(encoding="utf-8")) if gaez_metadata_path.exists() else {}
            for crop,path in layers.items():
                if crop.startswith("_") or not path: continue
                crop_metadata=metadata.get(crop)
                required=("provider","gaez_version","crop","land_utilization_type","water_regime",
                    "input_level","climate_period_or_scenario","units","source_url")
                if not isinstance(crop_metadata,dict) or any(not crop_metadata.get(key) for key in required):
                    warnings.append(f"GAEZ:{crop}: crop-specific FAO/IIASA layer metadata is incomplete; value omitted")
                    continue
                try:
                    summary=zonal_summary(path,geometry_geojson)
                    if summary and summary["count"]:
                        gaez_values[crop]=summary["mean"]
                        provenance[f"gaez:{crop}"]={"provider":"FAO/IIASA","product":crop_metadata.get("gaez_version"),
                            "layer_metadata":crop_metadata,"raster_path":path,"zonal_summary":summary}
                except Exception as exc: warnings.append(f"gaez:{crop}: {exc}")
        except Exception as exc: warnings.append(f"GAEZ config: {exc}")
    out["gaez_suitability_by_crop"]=gaez_values
    out["_provenance"]=provenance; out["_warnings"]=warnings
    return out


def extract_point_features(latitude, longitude):
    """Compatibility helper for the original point-based recommendation endpoint."""
    import os
    from .raster import sample_point
    env={
        "smap_soil_moisture":"SMAP_RASTER",
        "gpm_seasonal_rainfall_mm":"GPM_SEASONAL_RAINFALL_RASTER",
        "modis_ndvi":"MODIS_NDVI_RASTER",
        "ecostress_lst_c":"ECOSTRESS_LST_RASTER",
        "srtm_elevation_m":"SRTM_DEM_RASTER",
    }
    out={}; provenance={}; warnings=[]
    for key,var in env.items():
        path=os.getenv(var)
        out[key]=None
        if path:
            try:
                out[key]=sample_point(path,longitude,latitude)
                if out[key] is not None: provenance[key]={"raster_path":path,"sampling":"point"}
            except Exception as exc: warnings.append(f"{key}: {exc}")
    out["gaez_suitability_by_crop"]={}
    cfg=Path(__file__).resolve().parents[1]/"data/gaez_layers.json"
    metadata_path=Path(__file__).resolve().parents[1]/"data/gaez_metadata.json"
    if cfg.exists():
        try:
            metadata=json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.exists() else {}
            for crop,path in json.loads(cfg.read_text()).items():
                if crop.startswith("_") or not path: continue
                crop_metadata=metadata.get(crop)
                required=("provider","gaez_version","crop","land_utilization_type","water_regime",
                    "input_level","climate_period_or_scenario","units","source_url")
                if not isinstance(crop_metadata,dict) or any(not crop_metadata.get(key) for key in required):
                    warnings.append(f"GAEZ:{crop}: crop-specific FAO/IIASA layer metadata is incomplete; value omitted")
                    continue
                val=sample_point(path,longitude,latitude)
                if val is not None:
                    out["gaez_suitability_by_crop"][crop]=val
                    provenance[f"gaez:{crop}"]={"provider":"FAO/IIASA","product":crop_metadata.get("gaez_version"),
                        "layer_metadata":crop_metadata,"raster_path":path,"sampling":"point"}
        except Exception as exc: warnings.append(f"GAEZ: {exc}")
    out["_provenance"]=provenance; out["_warnings"]=warnings
    return out
