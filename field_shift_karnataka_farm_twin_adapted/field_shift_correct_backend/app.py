from datetime import date, timedelta
from pathlib import Path
import json, os, logging
import time
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel, Field, field_validator, model_validator
from nasa.power import fetch_daily, summarize_daily
from nasa.cmr import search_collections, search_granules
from nasa.earthdata import authenticate, search_product, download_granules
from nasa import gpm as gpm_service
from nasa.gpm_runs import run_availability as gpm_run_availability
from nasa import ecostress as ecostress_service
from nasa.srtm import acquire_district_dem
from nasa import satellite_indices as satellite_index_service
from processing.features import extract_point_features, extract_district_features
from engine.suitability import score_crops
from engine.rotation import rank_rotations
from engine.scenarios import evaluate_scenarios
from processing.climate_analysis import analyze_daily_parameters, seasonal_rainfall
from processing.evidence import build_evidence_report

load_dotenv()
logger = logging.getLogger("field_shift")
app = FastAPI(title="Field Shift - Karnataka Crop Rotation API", version="2.0.0")
app.add_middleware(GZipMiddleware,minimum_size=1000)
cors_origins = [origin.strip() for origin in os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if origin.strip()]
app.add_middleware(CORSMiddleware, allow_origins=cors_origins, allow_methods=["GET", "POST"], allow_headers=["Content-Type", "Accept"])
ROOT=Path(__file__).resolve().parent
LOCAL_DISTRICT_BOUNDARIES=ROOT/"data/karnataka_districts.geojson"
PRODUCTS=json.loads((ROOT/"data/earthdata_products.json").read_text())["products"]
DISTRICTS=json.loads((ROOT/"data/districts.json").read_text())["districts"]
DISTRICT_ALIASES={
    "bagalkot":"Bagalkote","bellary":"Ballari","belgaum":"Belagavi",
    "bangaloreurban":"Bengaluru Urban","bengaluruurban":"Bengaluru Urban",
    "bangalorerural":"Bengaluru Rural","bengalururural":"Bengaluru Rural",
    "bangaloresouth":"Ramanagara","bengalurusouth":"Ramanagara",
    "chamarajanagara":"Chamarajanagar","dakshinkannada":"Dakshina Kannada",
    "bijapur":"Vijayapura","chikballapur":"Chikkaballapura",
    "chikmagalur":"Chikkamagaluru","davangere":"Davanagere",
    "gulbarga":"Kalaburagi","kalaburgi":"Kalaburagi","shimoga":"Shivamogga","mysore":"Mysuru",
    "tumkur":"Tumakuru","yadgiri":"Yadgir","kolara":"Kolar",
}
DISTRICT_SERVICE_ALIASES={
    "Bagalkote":["Bagalkot"],"Ballari":["Bellary"],"Belagavi":["Belgaum"],
    "Bengaluru Urban":["Bangalore Urban"],"Bengaluru Rural":["Bangalore Rural"],
    "Chamarajanagar":["Chamarajanagara"],"Dakshina Kannada":["Dakshin Kannada"],
    "Vijayapura":["Bijapur"],"Chikkaballapura":["Chikballapur"],
    "Chikkamagaluru":["Chikmagalur"],"Davanagere":["Davangere"],
    "Kalaburagi":["Gulbarga"],"Shivamogga":["Shimoga"],"Mysuru":["Mysore"],
    "Tumakuru":["Tumkur"],"Yadgir":["Yadgiri"],
}
def _district_key(value):
    return "".join(ch.lower() for ch in value if ch.isalnum())
def _canonical_district(value):
    key=_district_key(value)
    return DISTRICT_ALIASES.get(key,next((name for name in DISTRICTS if _district_key(name)==key),None))

class FarmRequest(BaseModel):
    latitude: float = Field(ge=-90,le=90)
    longitude: float = Field(ge=-180,le=180)
    start_date: str | None = None
    end_date: str | None = None
    soil_type: str | None = None
    soil_ph: float | None = Field(default=None,ge=0,le=14)
    current_crop: str | None = None
    irrigation_available: bool | None = None
    season: str = "kharif"
    priority: str = "balanced"

    @field_validator("start_date", "end_date")
    @classmethod
    def valid_date(cls, value):
        if value is not None:
            try: date.fromisoformat(value)
            except ValueError as exc: raise ValueError("Dates must use YYYY-MM-DD format") from exc
        return value

    @field_validator("season")
    @classmethod
    def valid_season(cls, value):
        value = value.lower()
        if value not in {"kharif", "rabi", "summer"}: raise ValueError("Season must be kharif, rabi, or summer")
        return value

    @field_validator("priority")
    @classmethod
    def valid_priority(cls, value):
        value = value.lower()
        if value not in {"balanced", "water_saving", "soil_health", "risk"}: raise ValueError("Priority must be balanced, water_saving, soil_health, or risk")
        return value

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.start_date and self.end_date and date.fromisoformat(self.end_date) < date.fromisoformat(self.start_date):
            raise ValueError("end_date must be on or after start_date")
        return self

@app.get("/")
def root():
    return {"project":"Field Shift","status":"running","docs":"/docs"}

@app.get("/health")
def health():
    return {"status":"ok","api_version":"2.0.0"}

@app.get("/districts")
def districts():
    return {"state":"Karnataka","districts":DISTRICTS,"district_count":len(DISTRICTS),
            "boundary_status":"verified_local","boundary_source":"KSRSAC/K-GIS"}

@app.get("/data-sources")
def data_sources():
    return {
      "live_direct":{"NASA POWER":"Daily meteorology; live when queried, with successful responses cached for 12 hours; no Earthdata login."},
      "earthdata_catalogue":PRODUCTS,
      "gpm_imerg":{"product":"GPM_3IMERGDF","version":"07","doi":"10.5067/GPM/IMERGDF/DAY/07",
        "configured":gpm_service.credentials_configured(),"authentication_required":True,"subset_method":"NASA Harmony/HOSS",
        "measurements_bundled":False,
        "runs":{"early":"GPM_3IMERGDE V07","late":"GPM_3IMERGDL V07","final":"GPM_3IMERGDF V07"},
        "availability_endpoint":"/satellite/gpm/runs/availability"},
      "local_geospatial":{"district_boundaries":"KSRSAC/K-GIS EPSG:4326 GeoJSON",
                          "district_count":len(DISTRICTS),
                          "status":"verified_local" if LOCAL_DISTRICT_BOUNDARIES.is_file() else "unavailable",
                          "vijayanagara":"included" if LOCAL_DISTRICT_BOUNDARIES.is_file() else "unavailable",
                          "usage_terms":"Representational only; validate accuracy; not for legal or commercial use."},
      "local_layers":{"SMAP":"optional preprocessed GeoTIFF","GPM":"optional preprocessed GeoTIFF",
       "MODIS":"optional QA-screened NDVI GeoTIFF","ECOSTRESS":"optional QA-screened LST GeoTIFF",
       "SRTM":"optional clipped SRTMGL1 V003 DEM GeoTIFF",
       "GAEZ":"optional crop/scenario-specific FAO/IIASA GAEZ v5 raster"},
      "gaez_provider":{"name":"FAO and IIASA","is_nasa":False,"version":"GAEZ v5",
        "portal":"https://gaez.fao.org/","metadata_required_before_use":True},
      "earthdata_auth":{"configured":bool(os.getenv("EARTHDATA_TOKEN") or (os.getenv("EARTHDATA_USERNAME") and os.getenv("EARTHDATA_PASSWORD"))),
                        "required_for_granule_downloads":True},
      "download_policy":"Full-granule download endpoint is disabled for GPM, SMAP, MODIS, ECOSTRESS and SRTM; use product-specific spatial subset routes.",
      "important":"Catalogue entries are not downloaded data. Granules require Earthdata credentials and product-specific QA before use."
    }

@app.get("/earthdata/{product_key}/collections")
def collections(product_key: str):
    if product_key not in PRODUCTS: raise HTTPException(404,"Unknown product key")
    p=PRODUCTS[product_key]
    try: return {"product":p,"collections":search_collections(p["short_name"],p["version"])}
    except Exception as e: raise HTTPException(502,str(e))

@app.get("/earthdata/{product_key}/granules")
def granules(product_key: str, west:float, south:float, east:float, north:float,
             start:str, end:str, limit:int=20):
    if product_key not in PRODUCTS: raise HTTPException(404,"Unknown product key")
    p=PRODUCTS[product_key]
    try:
        items=search_granules(p["short_name"],p["version"],(west,south,east,north),(start,end),limit)
        return {"product":product_key,"count":len(items),"granules":items}
    except Exception as e: raise HTTPException(502,str(e))

@app.post("/earthdata/{product_key}/download")
def download(product_key: str, west:float, south:float, east:float, north:float,
             start:str, end:str, limit:int=5):
    if product_key not in PRODUCTS: raise HTTPException(404,"Unknown product key")
    if product_key in {"smap", "gpm", "gpm_early", "gpm_late", "modis", "ecostress_lst", "ecostress_et", "srtm"}:
        raise HTTPException(409, "This product requires its spatial-subset workflow; full-granule downloads are disabled.")
    p=PRODUCTS[product_key]
    try:
        authenticate()
        gs=search_product(p["short_name"],p["version"],(west,south,east,north),(start,end),limit)
        paths=download_granules(gs,"downloads/"+product_key)
        return {"product":product_key,"downloaded":[str(x) for x in paths],
                "message":"Raw granules downloaded. Apply product-specific QA and conversion before using them in recommendations."}
    except Exception as e: raise HTTPException(502,str(e))

@app.post("/recommendations")
def recommendations(req: FarmRequest):
    end=req.end_date or date.today().isoformat()
    start=req.start_date or (date.today()-timedelta(days=365)).isoformat()
    try:
        raw=fetch_daily(req.latitude,req.longitude,start,end)
        climate=summarize_daily(raw)
        parameters=raw["properties"]["parameter"]
        climate_detail=analyze_daily_parameters(parameters)
        season_months={"kharif":[6,7,8,9,10],"rabi":[11,12,1,2,3],"summer":[3,4,5]}.get(req.season,[6,7,8,9,10])
        seasonal=seasonal_rainfall(parameters,season_months)
        climate["seasonal_rainfall_p20_mm"]=seasonal.get("p20_mm")
        climate["seasonal_rainfall_p80_mm"]=seasonal.get("p80_mm")
        climate["seasonal_rainfall_median_mm"]=seasonal.get("p50_mm")
        satellite=extract_point_features(req.latitude,req.longitude)
        # If GPM/SMAP local layers exist, preserve them as independent observations.
        features={**climate,**satellite}
        soil={"type":req.soil_type,"ph":req.soil_ph,"irrigation_available":req.irrigation_available}
        crops=score_crops(features,soil,req.season,req.priority)
        rotations=rank_rotations(crops,years=3,season=req.season,previous_crop=req.current_crop)
        scenarios=evaluate_scenarios(features,soil,req.season,req.priority,current_crop=req.current_crop)
        evidence=build_evidence_report(features,[{"source":"NASA POWER","product":"Daily Point API","date_range":{"start":start,"end":end},"status":climate.get("source_status","live_nasa")}])
        return {"location":{"latitude":req.latitude,"longitude":req.longitude},
                "period":{"start":start,"end":end},
                "features":features,"data_sources":{"climate":climate.get("source_status","live_nasa"),
                    "satellite":"local_processed_rasters" if any(k in satellite.get("_provenance",{}) for k in ("smap_soil_moisture","gpm_seasonal_rainfall_mm","modis_ndvi","ecostress_lst_c")) else "unavailable"},
                "climate_analysis":climate_detail,"seasonal_analysis":seasonal,
                "soil_inputs":soil,"current_crop":req.current_crop,"crop_recommendations":crops[:8],"rotation_options":rotations,
                "scenario_analysis":scenarios,"evidence_report":evidence,
                "limitations":[
                    "NASA POWER climate summaries are fetched live.",
                    "Satellite features remain null unless processed GeoTIFF layers are configured.",
                    "Do not interpret prototype scores as agronomic guarantees; validate with local UAS/KVK advice and soil tests."
                ]}
    except Exception as e: raise HTTPException(502,f"Recommendation pipeline failed: {e}")


# Karnataka-wide district selector. Names are obtained from the government GIS layer.

@app.get("/karnataka/districts")
def karnataka_district_selector():
    import requests

    try:
        local=_load_verified_local_boundaries()
        return {"state":"Karnataka","districts":[f["properties"]["dtname"] for f in local["features"]],
                "source":"local_ksrsac_geojson","boundary_status":"verified_local"}
    except (OSError,ValueError,KeyError,TypeError) as exc:
        logger.warning("Local district names unavailable; trying NIC fallback: %s",exc)

    url = "https://webgis1.nic.in/nicstreet/rest/services/admin2024/MapServer/10/query"

    params = {
        "where": "stname='Karnataka'",
        "outFields": "dtname,dist_lgd,state_lgd",
        "returnGeometry": "false",
        "f": "json"
    }

    try:
        response = requests.get(url, params=params, timeout=12)
        response.raise_for_status()

        features = response.json().get("features", [])

        names = sorted({
            (f.get("attributes", {}).get("dtname") or "").strip()
            for f in features
            if f.get("attributes", {}).get("dtname")
        })

        if names:
            return {
                "state": "Karnataka",
                "districts": names,
                "source": "NIC admin2024 GIS",
                "boundary_status": "live"
            }

    except requests.RequestException:
        pass

    return {
        "state": "Karnataka",
        "districts": DISTRICTS,
        "source": "Local data/districts.json",
        "boundary_status": "fallback",
        "warning": "NIC GIS unavailable. Using local district list."
    }


def _validate_boundary_collection(payload):
    from shapely.geometry import shape
    features=payload.get("features") or []
    names=[]; parsed_geometries=[]
    for feature in features:
        props=feature.get("properties") or {}
        raw=(props.get("dtname") or props.get("district") or "").strip()
        canonical=_canonical_district(raw)
        if canonical not in DISTRICTS: raise ValueError(f"Unknown Karnataka district {raw!r}")
        geom_json=feature.get("geometry")
        if not geom_json: raise ValueError(f"Missing geometry for {raw}")
        geom=shape(geom_json)
        if geom.is_empty or not geom.is_valid or geom.geom_type not in {"Polygon","MultiPolygon"}:
            raise ValueError(f"Invalid district geometry for {raw}")
        west,south,east,north=geom.bounds
        if not (72 <= west < east <= 80 and 10 <= south < north <= 20):
            raise ValueError(f"District geometry outside Karnataka bounds: {raw}")
        props["dtname"]=canonical
        names.append(canonical)
        parsed_geometries.append((canonical,geom))
    if len(names)!=31 or set(names)!=set(DISTRICTS) or len(set(names))!=31:
        missing=sorted(set(DISTRICTS)-set(names))
        raise ValueError(f"Expected 31 unique district polygons; received {len(names)}, missing={missing}")
    for index,(left_name,left) in enumerate(parsed_geometries):
        for right_name,right in parsed_geometries[index+1:]:
            if left.intersects(right) and left.intersection(right).area > 1e-8:
                raise ValueError(f"District polygons overlap: {left_name} and {right_name}")
    return {"type":"FeatureCollection","features":features,"district_count":31}


from functools import lru_cache
@lru_cache(maxsize=1)
def _load_verified_local_boundaries():
    payload=json.loads(LOCAL_DISTRICT_BOUNDARIES.read_text(encoding="utf-8"))
    return _validate_boundary_collection(payload)


@app.get("/karnataka/boundaries")
def karnataka_boundaries():
    """Return a complete validated current boundary layer, cached only after validation."""
    try:
        return {**_load_verified_local_boundaries(),"source":"local_ksrsac_geojson"}
    except (OSError,ValueError,KeyError,TypeError) as exc:
        logger.warning("Local district GeoJSON unavailable or invalid; trying NIC fallback: %s",exc)
    import requests
    from shapely.geometry import shape
    url="https://webgis1.nic.in/nicstreet/rest/services/admin2024/MapServer/10/query"
    params={"where":"stname='Karnataka'","outFields":"dtname,stname,dist_lgd,state_lgd",
            "returnGeometry":"true","outSR":"4326","f":"geojson"}
    cache_dir=Path(os.getenv("FIELD_SHIFT_CACHE_DIR",ROOT/".cache"))/"district_boundaries"
    cache_dir.mkdir(parents=True,exist_ok=True)
    cache_file=cache_dir/"karnataka_all.geojson"
    from datetime import datetime, timezone, timedelta
    if cache_file.exists():
        try:
            record=json.loads(cache_file.read_text(encoding="utf-8"))
            if datetime.fromisoformat(record["cached_at"]) > datetime.now(timezone.utc)-timedelta(days=30):
                payload=_validate_boundary_collection(record["payload"])
                return {**payload,"source":"cached_nic_boundary"}
        except (OSError,ValueError,KeyError,json.JSONDecodeError):
            cache_file.unlink(missing_ok=True)
    last_error=None
    for attempt in range(2):
        try:
            response=requests.get(url,params=params,timeout=(4,10)); response.raise_for_status()
            payload=response.json()
            result=_validate_boundary_collection(payload)
            result["source"]="live_nic_boundary"
            cache_file.write_text(json.dumps({"cached_at":datetime.now(timezone.utc).isoformat(),"payload":result}),encoding="utf-8")
            return result
        except (requests.RequestException,RuntimeError,ValueError) as exc:
            last_error=exc
            if attempt<1: time.sleep(.3*(2**attempt))
    raise HTTPException(503,f"Current Karnataka district boundaries are unavailable or failed 31-district validation; no verified complete local boundary file is available. {last_error}")


@app.get("/karnataka/districts/{district}/boundary")
def karnataka_district_boundary(district: str):
    try:
        from shapely.geometry import mapping
        canonical=DistrictFarmRequest(district=district).district
        name,geom,_=_fetch_district_feature(canonical)
        return {"type":"FeatureCollection","features":[{"type":"Feature","properties":{"district":name},"geometry":mapping(geom)}],
                "source":_BOUNDARY_SOURCES.get(name,"live_nic_boundary")}
    except ValueError as e: raise HTTPException(404,str(e)) from e
    except RuntimeError as e: raise HTTPException(502,str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error retrieving district boundary")
        raise HTTPException(500,"Unexpected boundary retrieval error. Check backend logs.") from e


class DistrictFarmRequest(BaseModel):
    district: str
    start_date: str = "2026-06-01"
    end_date: str = "2026-10-31"
    soil_type: str | None = None
    soil_ph: float | None = Field(default=None,ge=0,le=14)
    current_crop: str | None = None
    irrigation_available: bool | None = None
    season: str = "kharif"
    priority: str = "balanced"

    @field_validator("district")
    @classmethod
    def known_district(cls, value):
        key = "".join(ch.lower() for ch in value if ch.isalnum())
        allowed = {"".join(ch.lower() for ch in name if ch.isalnum()): name for name in DISTRICTS}
        canonical=_canonical_district(value)
        if key not in allowed and canonical is None: raise ValueError("Select a district in Karnataka")
        return canonical

    @field_validator("start_date", "end_date")
    @classmethod
    def valid_date(cls, value):
        try: date.fromisoformat(value)
        except ValueError as exc: raise ValueError("Dates must use YYYY-MM-DD format") from exc
        return value

    @field_validator("season")
    @classmethod
    def valid_season(cls, value):
        value = value.lower()
        if value not in {"kharif", "rabi", "summer"}: raise ValueError("Season must be kharif, rabi, or summer")
        return value

    @field_validator("priority")
    @classmethod
    def valid_priority(cls, value):
        value = value.lower()
        if value not in {"balanced", "water_saving", "soil_health", "risk"}: raise ValueError("Priority must be balanced, water_saving, soil_health, or risk")
        return value

    @model_validator(mode="after")
    def ordered_dates(self):
        if date.fromisoformat(self.end_date) < date.fromisoformat(self.start_date):
            raise ValueError("end_date must be on or after start_date")
        return self

def _fetch_district_feature(district_name: str):
    import requests
    from shapely.geometry import shape
    from shapely.ops import unary_union
    try:
        collection=_load_verified_local_boundaries()
        canonical=_canonical_district(district_name)
        features=[f for f in collection["features"] if f["properties"]["dtname"]==canonical]
        if features:
            geom=unary_union([shape(f["geometry"]) for f in features])
            _BOUNDARY_SOURCES[canonical]="local_ksrsac_geojson"
            return canonical,geom,features
    except (OSError,ValueError,KeyError,TypeError) as exc:
        logger.warning("Local district GeoJSON unavailable or invalid; trying NIC GIS: %s",exc)
    url="https://webgis1.nic.in/nicstreet/rest/services/admin2024/MapServer/10/query"
    aliases=[district_name,*DISTRICT_SERVICE_ALIASES.get(district_name,[])]
    values=",".join("'"+value.replace("'","''")+"'" for value in aliases)
    params={"where":f"stname='Karnataka' AND dtname IN ({values})",
            "outFields":"dtname,stname,dist_lgd,state_lgd","returnGeometry":"true",
            "outSR":"4326","f":"geojson"}
    cache_dir=Path(os.getenv("FIELD_SHIFT_CACHE_DIR",ROOT/".cache"))/"district_boundaries"
    cache_dir.mkdir(parents=True,exist_ok=True)
    cache_file=cache_dir/("".join(ch.lower() for ch in district_name if ch.isalnum())+".json")
    cached=None
    if cache_file.exists():
        try:
            record=json.loads(cache_file.read_text(encoding="utf-8"))
            from datetime import datetime, timezone, timedelta
            if datetime.fromisoformat(record["cached_at"]) > datetime.now(timezone.utc)-timedelta(days=30):
                cached=record["payload"]
        except (OSError,ValueError,KeyError,json.JSONDecodeError):
            cache_file.unlink(missing_ok=True)
    last_error=None
    source="live_nic_boundary"
    for attempt in range(2):
        try:
            r=requests.get(url,params=params,timeout=(4,8)); r.raise_for_status()
            payload=r.json()
            if payload.get("error"):
                raise requests.RequestException("NIC GIS returned an error payload")
            feats=payload.get("features",[])
            if not feats:
                raise ValueError(f"District not found: {district_name}")
            # Persist only after full geometry validation below.
            break
        except requests.Timeout as exc:
            last_error=exc
        except requests.RequestException as exc:
            last_error=exc
        if attempt < 1:
            time.sleep(0.3 * (2 ** attempt))
    else:
        if cached:
            feats=cached.get("features",[])
            source="cached_nic_boundary"
        elif last_error:
            kind="timed out" if isinstance(last_error,requests.Timeout) else "is unavailable"
            raise RuntimeError(f"NIC GIS boundary service {kind}; no verified cached boundary is available for {district_name}.") from last_error
        else:
            raise RuntimeError(f"NIC GIS returned no district features for {district_name}.")
    if not feats: raise ValueError(f"District not found: {district_name}")
    if any(not x.get("geometry") for x in feats): raise RuntimeError("NIC GIS returned a district feature without geometry.")
    geom=unary_union([shape(x["geometry"]) for x in feats])
    if geom.is_empty or not geom.is_valid or geom.geom_type not in {"Polygon","MultiPolygon"}:
        raise RuntimeError("NIC GIS returned invalid district geometry.")
    if source == "live_nic_boundary":
        from datetime import datetime, timezone
        cache_file.write_text(json.dumps({"cached_at":datetime.now(timezone.utc).isoformat(),"payload":{"features":feats}}),encoding="utf-8")
    _BOUNDARY_SOURCES[district_name]=source
    return feats[0]["properties"]["dtname"],geom,feats

_BOUNDARY_SOURCES={}

def _power_district_summary(geom,start,end):
    from shapely.geometry import box
    from shapely.prepared import prep
    from nasa.power import fetch_daily
    import numpy as np, time, requests
    minx,miny,maxx,maxy=geom.bounds
    inside=prep(geom); pts=[]
    step=0.5
    x=minx
    while x<maxx:
        y=miny
        while y<maxy:
            cell=box(x,y,min(x+step,maxx),min(y+step,maxy)).intersection(geom)
            if not cell.is_empty and cell.area>0:
                p=cell.representative_point()
                if inside.contains(p): pts.append((p.y,p.x))
            y+=step
        x+=step
    # De-duplicate by approximate 0.5 degree cell centre.
    uniq={}
    for lat,lon in pts: uniq.setdefault((round(lat*2)/2,round(lon*2)/2),(lat,lon))
    pts=list(uniq.values())
    if not pts: raise RuntimeError("No NASA POWER sampling points found inside district")
    daily={}; statuses=set()
    for i,(lat,lon) in enumerate(pts):
        try:
            payload=fetch_daily(lat,lon,start,end,
                parameters=["T2M","T2M_MAX","T2M_MIN","PRECTOTCORR","RH2M","WS2M","ALLSKY_SFC_SW_DWN"],
                community="AG")
        except requests.Timeout as exc:
            raise RuntimeError("NASA POWER climate data request timed out. Retry with a shorter date range or try again later.") from exc
        except requests.RequestException as exc:
            raise RuntimeError("NASA POWER climate service is unavailable. Retry later.") from exc
        params=payload["properties"]["parameter"]
        statuses.add(payload.get("_field_shift_source_status","live_nasa"))
        for key,values in params.items():
            for day,value in values.items():
                if isinstance(value,(int,float)) and value>-900:
                    daily.setdefault((key,day),[]).append(float(value))
    by_param={}
    for (key,day),vals in daily.items():
        by_param.setdefault(key,{})[day]=float(np.mean(vals))
    def mean(key):
        vals=list(by_param.get(key,{}).values())
        return round(float(np.mean(vals)),3) if vals else None
    def total(key):
        vals=list(by_param.get(key,{}).values())
        return round(float(np.sum(vals)),3) if vals else None
    power_daily=[{"date":day,"precipitation_mm":round(float(val),3)}
                 for day,val in sorted(by_param.get("PRECTOTCORR",{}).items())]
    return {"mean_temperature_c":mean("T2M"),"mean_max_temperature_c":mean("T2M_MAX"),
            "mean_min_temperature_c":mean("T2M_MIN"),"rainfall_total_mm":total("PRECTOTCORR"),
            "power_daily_observations":power_daily,
            "mean_relative_humidity_pct":mean("RH2M"),"mean_wind_speed_m_s":mean("WS2M"),
            "mean_solar_radiation_mj_m2_day":mean("ALLSKY_SFC_SW_DWN"),
            "sample_points":len(pts),"source":"NASA POWER Daily API district grid-cell mean",
            "date_range":{"start":start,"end":end},
            "source_status":"cached_nasa" if statuses=={"cached_nasa"} else "live_nasa" if statuses=={"live_nasa"} else "mixed_live_cached_nasa"}

@app.post("/recommendations/district")
def district_recommendations(req: DistrictFarmRequest):
    try:
        from shapely.geometry import mapping
        district,geom,raw_features=_fetch_district_feature(req.district)
        climate=_power_district_summary(geom,req.start_date,req.end_date)
        power_daily_observations=climate.pop("power_daily_observations",[])
        boundary_geojson=mapping(geom)
        satellite=extract_district_features(boundary_geojson)
        features={**climate,**satellite}
        gpm= gpm_service.load_cached_summary(district,req.start_date,req.end_date)
        gpm_matches_request = bool(gpm
            and gpm.get("data_status") in {"available","cached"}
            and gpm.get("district","").casefold()==district.casefold()
            and gpm.get("start_date")==req.start_date
            and gpm.get("end_date")==req.end_date)
        if gpm_matches_request:
            features.update({
                "gpm_period_total_precipitation_mm":gpm.get("period_total_precipitation_mm"),
                "gpm_mean_daily_precipitation_mm":gpm.get("mean_daily_precipitation_mm"),
                "gpm_coverage_percentage":gpm.get("coverage_percentage",0),
                "gpm_mean_spatial_coverage_percentage":gpm.get("mean_spatial_coverage_percentage",0),
                "gpm_product":gpm.get("product"),"gpm_version":gpm.get("version"),
                "gpm_valid_observation_days":gpm.get("valid_observation_days",0),
                "gpm_requested_observation_days":gpm.get("requested_observation_days",0),
                "gpm_missing_observation_dates":gpm.get("missing_observation_dates",[]),
                "gpm_date_range_matches_request":True,
            })
        else:
            features.update({"gpm_period_total_precipitation_mm":None,"gpm_coverage_percentage":0,
                             "gpm_mean_daily_precipitation_mm":None,
                             "gpm_mean_spatial_coverage_percentage":0,
                             "gpm_valid_observation_days":0,"gpm_requested_observation_days":0,
                             "gpm_missing_observation_dates":[],"gpm_date_range_matches_request":False})
        season_months={"kharif":{6,7,8,9,10},"rabi":{11,12,1,2,3},"summer":{3,4,5}}[req.season]
        requested_months={ (date.fromisoformat(req.start_date)+timedelta(days=i)).month
            for i in range((date.fromisoformat(req.end_date)-date.fromisoformat(req.start_date)).days+1) }
        features["gpm_period_season_compatible"] = bool(requested_months and requested_months <= season_months)
        soil={"type":req.soil_type,"ph":req.soil_ph,"irrigation_available":req.irrigation_available}
        # The crop catalogue labels water_need_mm_season as indicative and locally
        # unvalidated. A short or partial rainfall total cannot be defensibly scored
        # against that seasonal estimate. Keep GPM in response evidence, while
        # preserving the established POWER-based ranking path and other features.
        scoring_features=dict(features)
        for key in ("gpm_period_total_precipitation_mm","gpm_mean_daily_precipitation_mm",
                    "gpm_coverage_percentage","gpm_mean_spatial_coverage_percentage",
                    "gpm_valid_observation_days","gpm_requested_observation_days",
                    "gpm_missing_observation_dates","gpm_product","gpm_version",
                    "gpm_date_range_matches_request","gpm_period_season_compatible",
                    "gpm_seasonal_rainfall_mm"):
            scoring_features.pop(key,None)
        crops=score_crops(scoring_features,soil,req.season,req.priority)
        rotations=rank_rotations(crops,years=3,season=req.season,previous_crop=req.current_crop)
        scenarios=evaluate_scenarios(scoring_features,soil,req.season,req.priority,current_crop=req.current_crop)
        requested_days=(date.fromisoformat(req.end_date)-date.fromisoformat(req.start_date)).days+1
        gpm_valid_days=(gpm.get("valid_observation_days",0) if gpm_matches_request else 0)
        gpm_requested_days=(gpm.get("requested_observation_days",requested_days) if gpm_matches_request else requested_days)
        missing_dates=(gpm.get("missing_observation_dates") or [
            row.get("date") for row in gpm.get("observations",[])
            if row.get("mean_precipitation_mm_day") is None]) if gpm_matches_request else []
        gpm_temporal_coverage=(gpm.get("coverage_percentage") if gpm_matches_request else None)
        period_within_season=bool(requested_months and requested_months <= season_months)
        gpm_warnings=[]
        if not gpm_matches_request:
            gpm_warnings.append("No available processed GPM summary exactly matches this district and recommendation period.")
        else:
            if missing_dates or gpm_valid_days < gpm_requested_days or (gpm_temporal_coverage is not None and gpm_temporal_coverage < 100):
                gpm_warnings.append("GPM temporal coverage is incomplete; missing daily observations remain unavailable and were not treated as zero.")
            if not period_within_season:
                gpm_warnings.append(f"The requested dates do not fall wholly within the selected {req.season} calendar window.")
        gpm_warnings.append("GPM rainfall is informational only and did not affect crop or rotation scores: catalogue seasonal crop-water estimates are indicative and not locally validated, and rainfall is not soil moisture or root-zone water availability.")
        rainfall_evidence={"data_status":"available" if gpm_matches_request else "unavailable",
            "source":"NASA GPM IMERG Final Run","product":"GPM_3IMERGDF",
            "version":"07","district":district,
            "observation_period":{"start":req.start_date,"end":req.end_date},
            "period_total_rainfall_mm":gpm.get("period_total_precipitation_mm") if gpm_matches_request else None,
            "mean_daily_rainfall_mm_day":gpm.get("mean_daily_precipitation_mm") if gpm_matches_request else None,
            "valid_observation_days":gpm_valid_days,
            "requested_observation_days":gpm_requested_days,
            "coverage_percentage":gpm_temporal_coverage if gpm_temporal_coverage is not None else 0,
            "missing_dates":missing_dates,
            "period_within_selected_season":period_within_season,
            "recommendation_influenced":False,
            "influence_reason":"Informational only; crop water-need estimates in the catalogue are explicitly indicative and locally unvalidated, so GPM totals are not converted into a crop suitability score.",
            "limitations":["Precipitation is not a measurement of soil moisture or root-zone water availability.",
                "A requested-period total is not assumed to represent a full crop growing-season water budget."],
            "warnings":gpm_warnings}
        source_metadata=[{"source":"NASA POWER","product":"Daily API district grid-cell sampling",
                          "date_range":{"start":req.start_date,"end":req.end_date},
                          "status":climate.get("source_status","live_nasa")}]
        source_metadata.append({"source":"NASA GPM IMERG","product":"GPM_3IMERGDF","version":"07",
            "status":(gpm or {}).get("source_status","unavailable") if gpm_matches_request else "unavailable",
            "run":"Final","coverage_percentage":(gpm or {}).get("coverage_percentage",0) if gpm_matches_request else 0,
            "date_range":{"start":req.start_date,"end":req.end_date}})
        for key,value in satellite.get("_provenance",{}).items():
            if isinstance(value,dict):
                source_metadata.append({"source":key,"status":"local raster configured",**value})
            else:
                source_metadata.append({"source":key,"status":"local raster configured","detail":str(value)})
        source_metadata.extend({"source":"raster_processing","status":"warning","detail":warning}
                               for warning in satellite.get("_warnings",[]))
        evidence=build_evidence_report(features,source_metadata)
        gpm_daily={row["date"]:row.get("mean_precipitation_mm_day") for row in ((gpm or {}).get("observations",[]) if gpm_matches_request else [])}
        power_daily={row["date"]:row["precipitation_mm"] for row in power_daily_observations}
        gpm_daily_normalized={day.replace("-",""):value for day,value in gpm_daily.items()}
        power_daily_normalized={day.replace("-",""):value for day,value in power_daily.items()}
        matched_days=sorted(day for day in set(gpm_daily_normalized)&set(power_daily_normalized)
                            if gpm_daily_normalized[day] is not None and power_daily_normalized[day] is not None)
        matching_days=len(matched_days)
        complete_comparison=matching_days==requested_days
        comparison={"available":bool(matching_days),"method":"same-calendar-day comparison of district means; products are not combined and agreement is not validation",
            "power_period_total_mm":climate.get("rainfall_total_mm"),
            "gpm_period_total_mm":gpm.get("period_total_precipitation_mm") if gpm_matches_request else None,
            "difference_gpm_minus_power_mm":round((gpm.get("period_total_precipitation_mm") or 0)-(climate.get("rainfall_total_mm") or 0),3) if gpm_matches_request and complete_comparison else None,
            "matching_days":matching_days,"requested_days":requested_days,"complete_comparison":complete_comparison,
            "matching_daily_observations":[{"date":f"{day[:4]}-{day[4:6]}-{day[6:8]}",
                "nasa_power_mm":power_daily_normalized[day],"gpm_mm":gpm_daily_normalized[day]} for day in matched_days]}
        return {"state":"Karnataka","district":district,
                "period":{"start":req.start_date,"end":req.end_date},
                "boundary_source":_BOUNDARY_SOURCES.get(district,"live_nic_boundary"),
                "data_sources":{"climate":climate.get("source_status","live_nasa"),
                                "boundary":_BOUNDARY_SOURCES.get(district,"live_nic_boundary"),
                                "satellite":"local_processed_rasters" if any(k in satellite.get("_provenance",{}) for k in ("smap_soil_moisture","gpm_seasonal_rainfall_mm","modis_ndvi","ecostress_lst_c")) else "unavailable",
            "gpm":"cached_gpm_final" if gpm_matches_request else "unavailable",
                                "gaez":"local_crop_suitability_rasters" if any(k.startswith("gaez:") for k in satellite.get("_provenance",{})) else "unavailable"},
                "features":features,"power_precipitation_observations":power_daily_observations,
                "precipitation_comparison":comparison,"rainfall_evidence":rainfall_evidence,
                "gpm_summary":gpm if gpm_matches_request else None,"soil_inputs":soil,"current_crop":req.current_crop,
                "crop_recommendations":crops[:8],"rotation_options":rotations,
                "scenario_analysis":scenarios,"evidence_report":evidence,
                "limitations":[
                    "NASA POWER district values are averages of coarse grid cells, not ground weather stations.",
                    "NASA GPM is reported as period-specific rainfall evidence when an exact district/date cache exists, but does not influence crop or rotation rankings because crop water-need estimates are indicative and not locally validated.",
                    "Other satellite summaries are only included when QA-screened GeoTIFF paths are configured.",
                    "Model scores are prototype decision support and require local agronomist verification.",
                    "GAEZ is crop-specific and only contributes when the corresponding crop raster is configured.",
                    "Prototype crop and rotation scores require local agronomic validation."
                ]}
    except HTTPException:
        raise
    except RuntimeError as e:
        raise HTTPException(502,str(e)) from e
    except Exception as e:
        logger.exception("Unexpected district recommendation failure")
        raise HTTPException(500,"Unexpected district recommendation error. Check backend logs.") from e


def _gpm_request(district: str, start_date: str, end_date: str):
    try:
        start=date.fromisoformat(start_date); end=date.fromisoformat(end_date)
    except ValueError as exc:
        raise HTTPException(422,"Dates must use YYYY-MM-DD format.") from exc
    if end < start:
        raise HTTPException(422,"end_date must be on or after start_date.")
    if (end-start).days+1 > 366:
        raise HTTPException(422,"GPM requests are limited to 366 days per processing request.")
    canonical=_canonical_district(district)
    if not canonical:
        raise HTTPException(404,"Select a district in Karnataka.")
    try:
        name,geometry,_=_fetch_district_feature(canonical)
    except Exception as exc:
        raise HTTPException(503,f"A verified geometry for {canonical} is unavailable: {exc}") from exc
    return name,geometry


@app.get("/satellite/gpm/status")
def gpm_status():
    return gpm_service.status()

@app.get("/satellite/gpm/runs/availability")
def gpm_runs_availability(west: float, south: float, east: float, north: float,
                          start: str = "2026-06-01", end: str = "2026-10-31"):
    try:
        return gpm_run_availability((west, south, east, north), start, end)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"NASA GPM run availability check failed: {exc}") from exc


@app.get("/satellite/gpm/process-status")
def gpm_process_status(district: str, start_date: str, end_date: str):
    name, _geometry = _gpm_request(district, start_date, end_date)
    return gpm_service.processing_status(name, start_date, end_date)


@app.get("/satellite/gpm/metadata")
def gpm_metadata():
    return {"source":"NASA GPM IMERG Final Run","product":"GPM_3IMERGDF","version":"07",
        "doi":"10.5067/GPM/IMERGDF/DAY/07","variable":"precipitation",
        "units":"mm/day","spatial_resolution":"0.1 degree (~10 km)",
        "temporal_resolution":"daily","run":"Final",
        "method_note":"The daily product is already expressed in mm/day. Period total sums daily district spatial means; it does not sum values across pixels.",
        "access_method":"NASA Earthdata CMR + earthaccess over supported Earthdata Cloud granule access.",
        "references":["https://gpm.nasa.gov/data/imerg","https://gpm.nasa.gov/data/directory",
                      "https://gpm.nasa.gov/resources/documents/imerg-v07-faq-applications-users"]}


@app.get("/satellite/gpm/district/{district}")
@app.get("/satellite/gpm/district/{district}/timeseries")
def gpm_district_timeseries(district: str, start_date: str, end_date: str):
    name,geometry=_gpm_request(district,start_date,end_date)
    cached=gpm_service.load_cached_summary(name,start_date,end_date)
    return cached or gpm_service.unavailable(name,start_date,end_date,
        "No processed GPM IMERG Final summary is cached for this district/date range. Use POST /satellite/gpm/process to discover, download and process NASA granules.")


@app.post("/satellite/gpm/process")
def gpm_process(background_tasks: BackgroundTasks, district: str, start_date: str, end_date: str):
    name,geometry=_gpm_request(district,start_date,end_date)
    cached=gpm_service.load_cached_summary(name,start_date,end_date)
    if cached:
        return cached
    if not gpm_service.queue_processing(name,start_date,end_date):
        return JSONResponse(status_code=202,content={"accepted":True,"already_running":True,
            "district":name,"start_date":start_date,"end_date":end_date,
            "processing":gpm_service.processing_status(name,start_date,end_date)})
    background_tasks.add_task(gpm_service.run_queued_process,name,start_date,end_date,geometry)
    return JSONResponse(status_code=202,content={"accepted":True,"district":name,
        "start_date":start_date,"end_date":end_date,
        "processing":gpm_service.processing_status(name,start_date,end_date)})


def _satellite_index_request(kind: str, district: str, start_date: str, end_date: str):
    try:
        first, last = date.fromisoformat(start_date), date.fromisoformat(end_date)
    except (TypeError, ValueError) as exc:
        raise HTTPException(422, "Dates must use YYYY-MM-DD format.") from exc
    if last < first:
        raise HTTPException(422, "end_date must be on or after start_date.")
    if (last-first).days+1 > 366:
        raise HTTPException(422, "Satellite requests are limited to 366 days.")
    canonical = _canonical_district(district)
    if not canonical:
        raise HTTPException(404, "Select a district in Karnataka.")
    try:
        name, geometry, _ = _fetch_district_feature(canonical)
    except Exception as exc:
        raise HTTPException(503, f"A verified geometry for {canonical} is unavailable: {exc}") from exc
    return name, geometry


@app.get("/satellite/indices/status")
def satellite_index_status():
    return satellite_index_service.status()


@app.get("/satellite/{kind}/metadata")
def satellite_index_metadata(kind: str):
    if kind not in satellite_index_service.PRODUCTS:
        raise HTTPException(404, "Supported products are modis and smap.")
    metadata = satellite_index_service.PRODUCTS[kind]
    references = {
        "modis": ["https://doi.org/10.5067/MODIS/MOD13Q1.061",
                  "https://lpdaac.usgs.gov/documents/621/MOD13_User_Guide_V61.pdf"],
        "smap": ["https://nsidc.org/data/SPL3SMP_E/versions/6",
                 "https://nsidc.org/sites/default/files/documents/user-guide/spl3smp_e-v006-userguide.pdf"],
    }
    return {**metadata, "references": references[kind],
        "access_method": ("AppEEARS MOD13Q1 area/date/layer subset with native-grid validation; no broader tile download on subset failure"
            if kind == "modis" else
            "Earthdata authentication + CMR granule discovery + local district quality-screening and extraction")}


@app.get("/satellite/{kind}/process-status")
def satellite_index_process_status(kind: str, district: str, start_date: str, end_date: str):
    if kind not in satellite_index_service.PRODUCTS:
        raise HTTPException(404, "Supported products are modis and smap.")
    name, _ = _satellite_index_request(kind, district, start_date, end_date)
    return satellite_index_service.processing_status(kind, name, start_date, end_date)


@app.get("/satellite/{kind}/district/{district}/timeseries")
def satellite_index_timeseries(kind: str, district: str, start_date: str, end_date: str):
    if kind not in satellite_index_service.PRODUCTS:
        raise HTTPException(404, "Supported products are modis and smap.")
    name, _ = _satellite_index_request(kind, district, start_date, end_date)
    result = satellite_index_service.load_summary(kind, name, start_date, end_date)
    if result.get("data_status") == "unavailable":
        result["processing"] = satellite_index_service.processing_status(kind, name, start_date, end_date)
        result["unavailable_reason"] = result["processing"].get("error") or result.get("unavailable_reason")
    return result


@app.post("/satellite/{kind}/process")
def satellite_index_process(background_tasks: BackgroundTasks, kind: str, district: str,
                            start_date: str, end_date: str):
    if kind not in satellite_index_service.PRODUCTS:
        raise HTTPException(404, "Supported products are modis and smap.")
    name, geometry = _satellite_index_request(kind, district, start_date, end_date)
    cached = satellite_index_service.load_summary(kind, name, start_date, end_date)
    if cached.get("data_status") == "cached" and not cached.get("partial_success"):
        return cached
    if not satellite_index_service.queue_processing(kind, name, start_date, end_date):
        return JSONResponse(status_code=202, content={"accepted": True, "already_running": True,
            "district": name, "start_date": start_date, "end_date": end_date,
            "processing": satellite_index_service.processing_status(kind, name, start_date, end_date)})
    background_tasks.add_task(satellite_index_service.run_queued_process,
        kind, name, start_date, end_date, geometry)
    return JSONResponse(status_code=202, content={"accepted": True, "district": name,
        "start_date": start_date, "end_date": end_date,
        "processing": satellite_index_service.processing_status(kind, name, start_date, end_date)})


@app.get("/satellite/ecostress/{kind}/district/{district}/timeseries")
def ecostress_timeseries(kind: str, district: str, start_date: str, end_date: str):
    try:
        request = DistrictFarmRequest(district=district, start_date=start_date, end_date=end_date)
        name, _geometry, _features = _fetch_district_feature(request.district)
        return ecostress_service.load_summary(kind, name, start_date, end_date)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"ECOSTRESS summary is unavailable: {exc}") from exc


@app.post("/satellite/ecostress/{kind}/district/{district}/process")
def ecostress_process(kind: str, district: str, start_date: str, end_date: str, max_granules: int = 40):
    try:
        request = DistrictFarmRequest(district=district, start_date=start_date, end_date=end_date)
        name, geometry, _features = _fetch_district_feature(request.district)
        return ecostress_service.retrieve_district(kind, name, geometry, start_date, end_date, max_granules)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"ECOSTRESS retrieval/processing failed: {exc}") from exc


@app.post("/satellite/srtm/district/{district}/process")
def srtm_process(district: str):
    try:
        request = DistrictFarmRequest(district=district)
        name, geometry, _features = _fetch_district_feature(request.district)
        return acquire_district_dem(name, geometry)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"NASA SRTM acquisition/processing failed: {exc}") from exc
