"""Acquire and clip only NASA SRTMGL1 V003 tiles for one Karnataka district.

Example: python scripts/acquire_srtm_district.py --district Dharwad
Requires Earthdata Login credentials or EARTHDATA_TOKEN in backend .env.
"""
from pathlib import Path
import argparse
import json
import sys

from dotenv import load_dotenv
from shapely.geometry import shape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from nasa.srtm import acquire_district_dem


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--district", required=True)
    args = parser.parse_args()
    features = json.loads((ROOT / "data/karnataka_districts.geojson").read_text(encoding="utf-8"))["features"]
    match = next((item for item in features if item["properties"].get("district", "").casefold() == args.district.casefold()), None)
    if match is None:
        raise SystemExit(f"Unknown district {args.district!r}; use a name from data/districts.json")
    result = acquire_district_dem(match["properties"]["district"], shape(match["geometry"]))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
