"""Transparent prototype ranking. Catalogue thresholds are indicative and not locally validated."""
import json
from pathlib import Path

CROPS = json.loads((Path(__file__).resolve().parents[1] / "data/crops.json").read_text())["crops"]

def _range_score(value, low, high):
    if value is None: return None
    if low <= value <= high: return 1.0
    distance = low-value if value < low else value-high
    return max(0.0, 1.0 - distance / max((high-low), 1))

def score_crops(features: dict, soil: dict, season: str = "kharif", priority: str = "balanced"):
    # Use only one precipitation product in the water score. A cached IMERG value
    # must match the request, have adequate temporal and spatial coverage, and align
    # with the selected crop season. Otherwise retain the established POWER score.
    gpm_coverage = float(features.get("gpm_coverage_percentage") or 0)
    gpm_spatial = float(features.get("gpm_mean_spatial_coverage_percentage") or 0)
    gpm_eligible = (features.get("gpm_period_total_precipitation_mm") is not None
        and features.get("gpm_date_range_matches_request") is True
        and features.get("gpm_period_season_compatible") is True
        and gpm_coverage >= 80 and gpm_spatial >= 80)
    if gpm_eligible:
        rainfall = features["gpm_period_total_precipitation_mm"]
        rainfall_source = "NASA GPM IMERG Final V07"
    elif features.get("gpm_seasonal_rainfall_mm") is not None:
        rainfall = features["gpm_seasonal_rainfall_mm"]
        rainfall_source = "configured GPM seasonal raster"
    else:
        rainfall = features.get("rainfall_total_mm")  # POWER remains the fallback, not combined with GPM.
        rainfall_source = "NASA POWER" if rainfall is not None else None
    temp = features.get("mean_temperature_c")  # Do not equate ECOSTRESS surface temperature with 2-m air temperature.
    soil_ph = soil.get("ph")
    weights = {"water":0.26,"temperature":0.20,"ph":0.16,"season":0.14,
               "drought":0.10,"soil_moisture":0.09,"vegetation":0.05}
    if priority == "water_saving":
        weights.update({"water":0.20,"drought":0.18,"soil_moisture":0.16})
    elif priority == "soil_health":
        weights.update({"water":0.18,"drought":0.08,"soil_moisture":0.12,"vegetation":0.08})

    gaez_map = features.get("gaez_suitability_by_crop", {})
    rows=[]
    for c in CROPS:
        temp_components=[
            _range_score(value,c["temp_min_c"],c["temp_max_c"])
            for value in (temp,features.get("mean_min_temperature_c"),features.get("mean_max_temperature_c"))
        ]
        valid_temp=[value for value in temp_components if value is not None]
        temp_score=sum(valid_temp)/len(valid_temp) if valid_temp else None
        ph_score = _range_score(soil_ph, c["ph_min"], c["ph_max"])
        season_score = 1.0 if season in c["season"] else 0.0
        water_score = None
        if rainfall is not None:
            # Do not convert irrigation availability into invented millimetres.
            water_score = min(1.0, max(0.0, rainfall) / max(c["water_need_mm_season"],1))
        sm = features.get("smap_soil_moisture")
        moisture_score = None if sm is None else min(1.0, max(0.0, float(sm)/0.30))
        ndvi = features.get("modis_ndvi")
        vegetation_score = None if ndvi is None else min(1.0, max(0.0, (float(ndvi)+1)/2))
        raw_gaez = gaez_map.get(c["name"])
        gaez_score = None if raw_gaez is None else min(1.0,max(0.0,float(raw_gaez)/100 if float(raw_gaez)>1 else float(raw_gaez)))
        scores={"water":water_score,"temperature":temp_score,"ph":ph_score,
                "season":season_score,"drought":c["drought_tolerance"]/5,
                "soil_moisture":moisture_score,"vegetation":vegetation_score,"gaez":gaez_score}
        # Add GAEZ only for the crop to which that specific raster belongs.
        w=dict(weights)
        if gaez_score is not None: w["gaez"]=0.10
        else: w["gaez"]=0.0
        active=[(w[k],v) for k,v in scores.items() if v is not None and w.get(k,0)>0]
        has_observation=any(value is not None for value in
            (temp,rainfall,soil_ph,moisture_score,vegetation_score,gaez_score))
        score=100*sum(a*b for a,b in active)/sum(a for a,_ in active) if has_observation else None
        used=[k for k in ("mean_temperature_c","mean_min_temperature_c","mean_max_temperature_c",
              "rainfall_total_mm","gpm_seasonal_rainfall_mm","smap_soil_moisture","modis_ndvi")
              if features.get(k) is not None]
        if gpm_eligible:
            used=[k for k in used if k not in {"rainfall_total_mm","gpm_seasonal_rainfall_mm"}]
            used.append("gpm_period_total_precipitation_mm")
        elif features.get("gpm_seasonal_rainfall_mm") is not None:
            used=[k for k in used if k!="rainfall_total_mm"]
        else:
            used=[k for k in used if k!="gpm_seasonal_rainfall_mm"]
        if gaez_score is not None: used.append("gaez_suitability_by_crop:"+c["name"])
        notes=[]
        if c["legume"]: notes.append("Legume phase may contribute biologically fixed nitrogen when managed appropriately.")
        if gaez_score is not None: notes.append("Crop-specific GAEZ suitability raster contributed to this crop score.")
        if moisture_score is not None: notes.append("SMAP surface soil moisture contributed; it is not a direct root-zone soil-moisture measurement.")
        if features.get("ecostress_lst_c") is not None:
            notes.append("ECOSTRESS land-surface temperature is retained as a separate thermal-context observation, not treated as 2-m air temperature.")
        if soil.get("type"):
            notes.append("soil type was recorded but not scored because the crop catalogue has no sourced soil-type suitability rules.")
        if soil_ph is not None:
            notes.append("Soil pH was supplied as a farmer input and is not independently lab-verified by this application.")
        if soil.get("irrigation_available"):
            notes.append("Irrigation availability was recorded; no synthetic rainfall credit was added.")
        if rainfall is not None:
            notes.append(f"The water score uses {rainfall_source}; the two precipitation products are not combined or treated as independent evidence.")
            notes.append("Period rainfall is compared with the indicative seasonal crop-water estimate; interpret only when dates align with the growing season.")
        if features.get("gpm_period_total_precipitation_mm") is not None and not gpm_eligible:
            notes.append("GPM is available as supporting context but was excluded from water scoring because its date/season match or temporal/spatial coverage did not meet the 80% prototype threshold.")
        if not used: notes.append("No climate/satellite measurements available; this ordering is driven by indicative catalogue defaults and season only.")
        observed=[]
        if temp is not None: observed.append("mean_temperature_c")
        if rainfall is not None: observed.append("rainfall")
        if soil_ph is not None: observed.append("farmer_reported_soil_ph")
        if sm is not None: observed.append("smap_soil_moisture")
        if ndvi is not None: observed.append("modis_ndvi")
        if gaez_score is not None: observed.append("crop_specific_gaez")
        risks=[]
        if not observed: risks.append("No measured climate or satellite evidence is available for this crop score.")
        if season_score == 0: risks.append(f"Catalogue does not list {season} as a supported season.")
        if water_score is not None and water_score < 0.5: risks.append("Observed period rainfall is below half the catalogue seasonal water-need estimate; rainfall period may not equal a full growing season.")
        if ph_score is not None and ph_score < 1: risks.append("Reported soil pH falls outside the indicative catalogue range.")
        support=[name for name,value in (("temperature",temp_score),("soil pH",ph_score),("season",season_score),("period rainfall",water_score),("surface soil moisture",moisture_score),("vegetation",vegetation_score)) if value is not None and value >= .7]
        rows.append({"crop":c["name"],"score":round(score,1) if score is not None else None,"legume":c["legume"],
                     "family":c.get("family"),"supported_seasons":c.get("season",[]),
                     "season_compatible":season in c.get("season",[]),
                     "water_need_mm_season":c["water_need_mm_season"],"scores":scores,
                     "features_used":used,"rainfall_source_used":rainfall_source,
                     "evidence_coverage_pct":round(len(observed)/5*100,1),
                     "supporting_factors":support,"risks":risks,"notes":notes,
                     "recommendation_status":"prototype_ranked" if score is not None else "insufficient_evidence",
                     "validation_status":"prototype_unvalidated",
                     "model_notice":"Prototype decision-support recommendation — requires local agronomist verification."})
    return sorted(rows,key=lambda x:(x["season_compatible"],x["score"] or 0),reverse=True)
