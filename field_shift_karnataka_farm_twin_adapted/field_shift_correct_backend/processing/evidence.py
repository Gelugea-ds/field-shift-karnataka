"""Build transparent provenance and confidence summaries for recommendations."""
from datetime import datetime, timezone


def build_evidence_report(features: dict, source_metadata: list[dict] | None = None) -> dict:
    source_metadata=source_metadata or []
    evidence=[]
    known={
      "mean_temperature_c":("NASA POWER","2-m air temperature","°C"),
      "mean_max_temperature_c":("NASA POWER","daily maximum 2-m air temperature","°C"),
      "mean_min_temperature_c":("NASA POWER","daily minimum 2-m air temperature","°C"),
      "rainfall_total_mm":("NASA POWER","accumulated corrected precipitation","mm"),
      "mean_relative_humidity_pct":("NASA POWER","2-m relative humidity","%"),
      "mean_wind_speed_m_s":("NASA POWER","10-m wind speed","m/s"),
      "mean_solar_radiation_mj_m2_day":("NASA POWER","all-sky surface shortwave radiation","MJ/m²/day"),
      "gpm_seasonal_rainfall_mm":("GPM IMERG","seasonal precipitation composite","mm"),
      "smap_soil_moisture":("SMAP","surface soil-moisture retrieval","m³/m³"),
      "modis_ndvi":("MODIS","vegetation index","unitless"),
      "ecostress_lst_c":("ECOSTRESS","land-surface temperature","°C"),
      "gaez_suitability_by_crop":("FAO/IIASA GAEZ","crop-specific suitability","layer-defined")}
    for key,(source,meaning,units) in known.items():
        value=features.get(key)
        if value is not None:
            evidence.append({"feature":key,"value":value,"source":source,"meaning":meaning,"units":units,"status":"available"})
        else:
            evidence.append({"feature":key,"value":None,"source":source,"meaning":meaning,"units":units,"status":"not_configured_or_missing"})
    available=sum(1 for x in evidence if x["status"]=="available")
    coverage=round(available/len(evidence)*100,1) if evidence else 0
    return {"generated_at":datetime.now(timezone.utc).isoformat(),"feature_coverage_pct":coverage,
            "available_feature_count":available,"tracked_feature_count":len(evidence),
            "evidence":evidence,"source_metadata":source_metadata,
            "data_coverage_label":"low" if coverage<35 else "moderate" if coverage<70 else "high",
            "scientific_validation_status":"prototype_unvalidated",
            "caveat":"Feature coverage is not scientific accuracy. Product QA, spatial resolution, date coverage and local agronomic validation still determine reliability."}
