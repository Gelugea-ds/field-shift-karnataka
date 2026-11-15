"""NASA POWER daily point API client. POWER is the live, no-Earthdata-login climate source."""
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
import hashlib, json, os, time
import requests

BASE = "https://power.larc.nasa.gov/api/temporal/daily/point"
DEFAULT_PARAMETERS = ["T2M", "T2M_MAX", "T2M_MIN", "PRECTOTCORR", "RH2M", "WS2M", "ALLSKY_SFC_SW_DWN"]

def fetch_daily(latitude: float, longitude: float, start: str, end: str,
                parameters=None, community: str = "AG") -> dict:
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("Latitude/longitude outside valid range")
    params = {
        "parameters": ",".join(parameters or DEFAULT_PARAMETERS),
        "community": community,
        "longitude": longitude,
        "latitude": latitude,
        "start": start.replace("-", ""),
        "end": end.replace("-", ""),
        "format": "JSON",
        "time-standard": "UTC",
    }
    cache_root = Path(os.getenv("FIELD_SHIFT_CACHE_DIR", Path(__file__).resolve().parents[1] / ".cache")) / "nasa_power"
    cache_root.mkdir(parents=True, exist_ok=True)
    cache_file = cache_root / (hashlib.sha256(json.dumps(params, sort_keys=True).encode()).hexdigest() + ".json")
    if cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            if datetime.fromisoformat(cached["cached_at"]) > datetime.now(timezone.utc) - timedelta(hours=12):
                cached["payload"]["_field_shift_source_status"] = "cached_nasa"
                return cached["payload"]
        except (ValueError, KeyError, OSError, json.JSONDecodeError):
            cache_file.unlink(missing_ok=True)
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(BASE, params=params, timeout=(8, 30))
            response.raise_for_status()
            payload = response.json()
            break
        except (requests.Timeout, requests.ConnectionError, requests.HTTPError) as exc:
            last_error = exc
            if attempt == 2:
                raise
            time.sleep(0.4 * (2 ** attempt))
    if "properties" not in payload or "parameter" not in payload["properties"]:
        raise RuntimeError(f"Unexpected NASA POWER response: {payload}")
    payload["_field_shift_source_status"] = "live_nasa"
    cache_file.write_text(json.dumps({"cached_at": datetime.now(timezone.utc).isoformat(), "payload": payload}), encoding="utf-8")
    return payload

def summarize_daily(payload: dict) -> dict:
    params = payload["properties"]["parameter"]
    def values(key):
        vals = [v for v in params.get(key, {}).values() if isinstance(v, (int, float)) and v > -900]
        return vals
    def mean(key):
        v = values(key)
        return round(sum(v)/len(v), 3) if v else None
    def total(key):
        v = values(key)
        return round(sum(v), 3) if v else None
    return {
        "mean_temperature_c": mean("T2M"),
        "mean_max_temperature_c": mean("T2M_MAX"),
        "mean_min_temperature_c": mean("T2M_MIN"),
        "rainfall_total_mm": total("PRECTOTCORR"),
        "mean_relative_humidity_pct": mean("RH2M"),
        "mean_wind_speed_m_s": mean("WS2M"),
        "mean_solar_radiation_mj_m2_day": mean("ALLSKY_SFC_SW_DWN"),
        "days_returned": len(next(iter(params.values()), {})),
        "source": "NASA POWER Daily Point API",
        "time_standard": "UTC",
        "source_status": payload.get("_field_shift_source_status", "live_nasa"),
    }
