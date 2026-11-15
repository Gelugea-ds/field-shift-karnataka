"""Public NASA CMR collection/granule metadata search; no Earthdata login needed for metadata."""
import requests
BASE = "https://cmr.earthdata.nasa.gov/search"

def search_collections(short_name: str, version: str, page_size: int = 10):
    r = requests.get(f"{BASE}/collections.json",
                     params={"short_name": short_name, "version": version, "page_size": page_size},
                     timeout=45)
    r.raise_for_status()
    return r.json().get("feed", {}).get("entry", [])

def search_granules(short_name: str, version: str, bbox: tuple,
                    temporal: tuple, page_size: int = 20):
    r = requests.get(f"{BASE}/granules.json", params={
        "short_name": short_name, "version": version,
        "bounding_box": ",".join(map(str, bbox)),
        "temporal": f"{temporal[0]}T00:00:00Z,{temporal[1]}T23:59:59Z",
        "page_size": page_size
    }, timeout=60)
    r.raise_for_status()
    return r.json().get("feed", {}).get("entry", [])
