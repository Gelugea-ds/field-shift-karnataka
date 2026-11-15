"""NASA Earthdata discovery and download using earthaccess (loaded lazily)."""
import os
from pathlib import Path

def authenticate(username=None, password=None):
    try:
        import earthaccess
    except ImportError as exc:
        raise RuntimeError("earthaccess is not installed. Run: pip install -r requirements.txt") from exc
    token = os.getenv("EARTHDATA_TOKEN")
    username = username or os.getenv("EARTHDATA_USERNAME")
    password = password or os.getenv("EARTHDATA_PASSWORD")
    if token:
        login=earthaccess.login(strategy="environment", persist=False)
        if not login:
            raise RuntimeError("NASA Earthdata token authentication failed; verify EARTHDATA_TOKEN.")
        return login
    if username and password:
        login=earthaccess.login(strategy="environment", persist=False)
        if not login:
            raise RuntimeError("NASA Earthdata environment login did not authenticate; verify EARTHDATA_USERNAME and EARTHDATA_PASSWORD.")
        return login
    raise RuntimeError("NASA Earthdata authentication is required. Set EARTHDATA_TOKEN or EARTHDATA_USERNAME and EARTHDATA_PASSWORD in the backend .env file; interactive login is disabled for safe API operation.")

def search_product(short_name: str, version: str, bbox: tuple,
                   temporal: tuple, count: int = 20):
    try:
        import earthaccess
    except ImportError as exc:
        raise RuntimeError("earthaccess is not installed. Run: pip install -r requirements.txt") from exc
    if len(bbox) != 4 or len(temporal) != 2:
        raise ValueError("bbox and temporal must have 4 and 2 values")
    return earthaccess.search_data(short_name=short_name,version=str(version),
        bounding_box=tuple(map(float,bbox)),temporal=temporal,count=count)

def download_granules(granules, destination="downloads"):
    try:
        import earthaccess
    except ImportError as exc:
        raise RuntimeError("earthaccess is not installed. Run: pip install -r requirements.txt") from exc
    destination=Path(destination)
    destination.mkdir(parents=True,exist_ok=True)
    if not granules: return []
    existing=[]; pending=[]
    for granule in granules:
        names=[]
        try:
            for link in granule.data_links():
                name=Path(link.split("?",1)[0]).name
                if name: names.append(name)
        except (AttributeError,TypeError):
            names=[]
        present=[destination/name for name in names if (destination/name).is_file() and (destination/name).stat().st_size>0]
        if names and len(present)==len(names) and all(_is_valid_gpm_file(p) for p in present):
            existing.extend(present)
        else:
            pending.append(granule)
    downloaded=earthaccess.download(pending,local_path=str(destination)) if pending else []
    # earthaccess can return nested lists or None for individual failures. Keep only
    # concrete, non-empty local files; the caller performs format-aware validation.
    paths=[]
    def collect(value):
        if value is None: return
        if isinstance(value,(list,tuple)):
            for child in value: collect(child)
        else:
            path=Path(value)
            if path.is_file() and path.stat().st_size > 1024: paths.append(path)
    collect(downloaded)
    return list(dict.fromkeys([*existing,*paths]))


def _is_valid_gpm_file(path):
    if not path.is_file() or path.stat().st_size <= 1024:
        return False
    try:
        import xarray as xr
        with xr.open_dataset(path, decode_cf=True, mask_and_scale=True) as ds:
            return "precipitation" in ds.data_vars and any(name in ds.coords for name in ("lat", "latitude")) and any(name in ds.coords for name in ("lon", "longitude"))
    except Exception:
        return False
