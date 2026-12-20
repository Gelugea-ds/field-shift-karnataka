"""Climate indicators inspired by FARM TWIN, implemented for Field Shift.

Input format: NASA POWER daily parameter dictionary, where each parameter maps
YYYYMMDD to a numeric value. Values marked <= -900 are treated as missing.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timedelta
from statistics import mean


def _valid(v):
    try:
        x=float(v)
        return x if x > -900 else None
    except (TypeError, ValueError):
        return None


def _percentile(values, q):
    vals=sorted(float(x) for x in values if x is not None)
    if not vals: return None
    if len(vals)==1: return round(vals[0],3)
    pos=(len(vals)-1)*q
    lo=int(pos); hi=min(lo+1,len(vals)-1); frac=pos-lo
    return round(vals[lo]*(1-frac)+vals[hi]*frac,3)


def analyze_daily_parameters(parameters: dict, dry_day_threshold_mm: float = 1.0) -> dict:
    """Calculate daily/monthly/annual and seasonal climate indicators."""
    rain=parameters.get("PRECTOTCORR", {})
    tmax=parameters.get("T2M_MAX", {})
    tmean=parameters.get("T2M", {})
    rh=parameters.get("RH2M", {})
    dates=sorted(set(rain)|set(tmax)|set(tmean)|set(rh))
    parsed=[]
    for key in dates:
        try: d=datetime.strptime(str(key),"%Y%m%d").date()
        except ValueError: continue
        parsed.append((d,key))
    if not parsed:
        return {"status":"insufficient_data","message":"No valid daily observations supplied."}

    monthly=defaultdict(list); annual=defaultdict(list); daily_rain=[]
    for d,k in parsed:
        p=_valid(rain.get(k)); tx=_valid(tmax.get(k)); tm=_valid(tmean.get(k)); h=_valid(rh.get(k))
        if p is not None:
            monthly[d.month].append(p); annual[d.year].append(p); daily_rain.append((d,p))
    annual_totals={str(y):round(sum(v),2) for y,v in annual.items()}
    monthly_climatology={str(m):round(mean(v),2) for m,v in monthly.items() if v}
    longest=0; current=0; previous_date=None
    for day,p in sorted(daily_rain):
        # A gap in valid observations breaks the run. Missing dates cannot be
        # assumed dry simply because the next available observation is dry.
        if previous_date is not None and day-previous_date != timedelta(days=1):
            current=0
        if p < dry_day_threshold_mm:
            current+=1; longest=max(longest,current)
        else: current=0
        previous_date=day
    years=sorted(annual)
    annual_values=[sum(annual[y]) for y in years]
    monthly_means=[mean(v) for v in monthly.values() if v]
    temp_values=[_valid(tmean.get(k)) for _,k in parsed]
    max_values=[_valid(tmax.get(k)) for _,k in parsed]
    rh_values=[_valid(rh.get(k)) for _,k in parsed]
    temp_values=[x for x in temp_values if x is not None]
    max_values=[x for x in max_values if x is not None]
    rh_values=[x for x in rh_values if x is not None]
    expected=(parsed[-1][0]-parsed[0][0]).days+1
    completeness=round(100*len(daily_rain)/expected,1) if expected else None
    return {
      "status":"ok", "date_range":{"start":str(parsed[0][0]),"end":str(parsed[-1][0])},
      "valid_rain_days":len(daily_rain),"expected_days":expected,"rainfall_completeness_pct":completeness,
      "annual_rainfall_mm":annual_totals,"annual_rainfall_p20_mm":_percentile(annual_values,.20),
      "annual_rainfall_p80_mm":_percentile(annual_values,.80),
      "mean_annual_rainfall_mm":round(mean(annual_values),2) if annual_values else None,
      "monthly_rainfall_climatology_mm":monthly_climatology,
      "longest_dry_spell_days":longest,
      "mean_temperature_c":round(mean(temp_values),2) if temp_values else None,
      "mean_max_temperature_c":round(mean(max_values),2) if max_values else None,
      "mean_relative_humidity_pct":round(mean(rh_values),2) if rh_values else None,
      "notes":["Percentiles are calculated across available annual totals; short/incomplete records should not be treated as climatology.",
               "Dry spell uses consecutive valid rainfall observations below the configured threshold."]
    }


def seasonal_rainfall(parameters: dict, months: list[int]) -> dict:
    """Return per-year seasonal totals and percentile summaries for chosen months."""
    rain=parameters.get("PRECTOTCORR", {})
    by_year=defaultdict(float); counts=defaultdict(int)
    for key,value in rain.items():
        try: d=datetime.strptime(str(key),"%Y%m%d").date()
        except ValueError: continue
        v=_valid(value)
        if d.month in months and v is not None:
            by_year[d.year]+=v; counts[d.year]+=1
    totals={str(y):round(v,2) for y,v in sorted(by_year.items())}
    vals=list(by_year.values())
    return {"months":months,"annual_seasonal_totals_mm":totals,
            "p20_mm":_percentile(vals,.20),"p50_mm":_percentile(vals,.50),"p80_mm":_percentile(vals,.80),
            "valid_years":len(vals),"valid_day_counts":{str(y):n for y,n in counts.items()}}
