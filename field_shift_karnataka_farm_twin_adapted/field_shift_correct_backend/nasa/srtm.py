"""Optional SRTM 1-arc-second DEM downloader via OpenTopography (not a NASA Earthdata endpoint)."""
import os, requests
from pathlib import Path

def download_srtm(bbox, output="downloads/karnataka_srtm.tif", api_key=None):
    key = api_key or os.getenv("OPENTOPOGRAPHY_API_KEY")
    if not key:
        raise RuntimeError("Set OPENTOPOGRAPHY_API_KEY. This SRTM download uses OpenTopography.")
    west, south, east, north = bbox
    url = "https://portal.opentopography.org/API/globaldem"
    params = {"demtype":"SRTMGL1","south":south,"north":north,"west":west,
              "east":east,"outputFormat":"GTiff","API_Key":key}
    r = requests.get(url, params=params, timeout=180)
    r.raise_for_status()
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    Path(output).write_bytes(r.content)
    return output
