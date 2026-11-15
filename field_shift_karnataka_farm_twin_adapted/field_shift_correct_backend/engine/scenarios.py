"""Transparent baseline/dry/wet/hot sensitivity analysis for crop rankings."""
from copy import deepcopy
from engine.suitability import score_crops
from engine.rotation import rank_rotations


def evaluate_scenarios(features: dict, soil: dict, season: str="kharif", priority: str="balanced", top_n: int=5, current_crop=None):
    base=deepcopy(features)
    gpm_raster_rain=base.get("gpm_seasonal_rainfall_mm")
    if gpm_raster_rain is not None:
        rain=float(gpm_raster_rain)
        rainfall_feature="gpm_seasonal_rainfall_mm"
        rainfall_source="configured GPM seasonal raster"
        gpm_provenance=base.get("_provenance",{}).get("gpm_seasonal_rainfall_mm")
    else:
        rain=base.get("rainfall_total_mm")
        rainfall_feature="rainfall_total_mm" if rain is not None else None
        rainfall_source="NASA POWER" if rain is not None else None
        gpm_provenance=None
    p20=base.get("seasonal_rainfall_p20_mm")
    p80=base.get("seasonal_rainfall_p80_mm")
    scenarios={"baseline":base,"dry":deepcopy(base),"wet":deepcopy(base),"hot":deepcopy(base)}
    if p20 is not None:
        # These percentiles are supplied by the NASA POWER seasonal analysis.
        scenarios["dry"].pop("gpm_seasonal_rainfall_mm",None)
        scenarios["dry"]["rainfall_total_mm"]=p20
        dry_rain=float(p20)
        dry_source="NASA POWER seasonal P20 input"
        dry_origin="seasonal P20 scenario input"
        dry_synthetic=False
    elif rain is not None:
        scenarios["dry"][rainfall_feature]=max(0,float(rain)*.70)
        dry_rain=max(0,float(rain)*.70)
        dry_source=rainfall_source
        dry_origin="synthetic 30% rainfall reduction"
        dry_synthetic=True
    else:
        dry_rain=None; dry_source=None; dry_origin="no rainfall input available"; dry_synthetic=False
    if p80 is not None:
        scenarios["wet"].pop("gpm_seasonal_rainfall_mm",None)
        scenarios["wet"]["rainfall_total_mm"]=p80
        wet_rain=float(p80)
        wet_source="NASA POWER seasonal P80 input"
        wet_origin="seasonal P80 scenario input"
        wet_synthetic=False
    elif rain is not None:
        scenarios["wet"][rainfall_feature]=float(rain)*1.30
        wet_rain=float(rain)*1.30
        wet_source=rainfall_source
        wet_origin="synthetic 30% rainfall increase"
        wet_synthetic=True
    else:
        wet_rain=None; wet_source=None; wet_origin="no rainfall input available"; wet_synthetic=False
    if base.get("mean_temperature_c") is not None:
        scenarios["hot"]["mean_temperature_c"]=float(base["mean_temperature_c"])+2.0
    scenario_rainfall={
        "baseline":{"rainfall_mm":rain,"source":rainfall_source,
            "value_origin":"supplied baseline feature" if rain is not None else "no rainfall input available",
            "synthetic":False},
        "dry":{"rainfall_mm":dry_rain,"source":dry_source,"value_origin":dry_origin,
            "synthetic":dry_synthetic},
        "wet":{"rainfall_mm":wet_rain,"source":wet_source,"value_origin":wet_origin,
            "synthetic":wet_synthetic},
        "hot":{"rainfall_mm":rain,"source":rainfall_source,
            "value_origin":"supplied baseline feature" if rain is not None else "no rainfall input available",
            "synthetic":False},
    }
    results={}
    for name,scenario_features in scenarios.items():
        crops=score_crops(scenario_features,soil,season,priority)
        rainfall_info=scenario_rainfall[name]
        if rainfall_info["synthetic"]:
            adjustment="30% reduction" if name=="dry" else "30% increase"
            for crop in crops:
                if crop.get("rainfall_source_used"):
                    crop["rainfall_source_used"]=f"{rainfall_info['source']} (synthetic scenario: {adjustment})"
        elif rainfall_info["value_origin"].startswith("seasonal P"):
            for crop in crops:
                if crop.get("rainfall_source_used"):
                    crop["rainfall_source_used"]=rainfall_info["source"]
        rotations=rank_rotations(crops,years=3,top_n=top_n,season=season,previous_crop=current_crop)
        results[name]={"crop_rankings":crops[:top_n],"rotation_options":rotations,
                       "assumptions":_assumptions(name,rain,p20,p80),
                       "rainfall_scenario":{**rainfall_info,
                           "configured_gpm_raster_available":gpm_raster_rain is not None,
                           "configured_gpm_raster_provenance":gpm_provenance}}
    return {"method":"rule-based sensitivity scenarios; not a forecast","scenarios":results}


def _assumptions(name,rain,p20,p80):
    if name=="baseline": return ["Uses supplied observed-period features."]
    if name=="dry": return ["Uses seasonal P20 rainfall when available; otherwise applies a 30% rainfall reduction.","This is a stress-test assumption, not a climate projection."]
    if name=="wet": return ["Uses seasonal P80 rainfall when available; otherwise applies a 30% rainfall increase.","This is a stress-test assumption, not a climate projection."]
    return ["Adds 2°C to mean air temperature as a sensitivity test, not a forecast."]
