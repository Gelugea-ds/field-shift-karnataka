# Field Shift — backend

Field Shift is an existing React/Vite + FastAPI prototype for Karnataka farm decision support. It reports source availability and prototype limitations instead of substituting illustrative values for measurements.

## Architecture and current data status

| Source | Runtime status | Measurements in recommendations |
|---|---|---|
| NASA POWER Daily API | Live point/district-grid queries; 3 attempts; 12-hour successful-response disk cache | Temperature, corrected precipitation, humidity, wind and solar, with period and live/cached status |
| KSRSAC/K-GIS district boundary GeoJSON | Bundled, transformed EPSG:32643 to EPSG:4326; 31 names and valid non-overlapping polygons; served locally. NIC admin2024 is the live network fallback, with successful results cached 30 days. | Full district polygons, including Vijayanagara |
| SMAP SPL3SMP_E.006 | CMR + NASA Harmony/HOSS spatial, temporal and variable subsets with QA processing | Explicit district process request; surface soil moisture (top ~5 cm average), not root-zone |
| GPM IMERG Final GPM_3IMERGDF.07 | CMR run-availability endpoint distinguishes Early/Late/Final; no 2026 Final granules in audit | Final is unavailable for the study period; Early/Late are separate products. |
| MODIS MOD13Q1.061 | AppEEARS district/date/layer subset, native-grid validation, strict QA processing, resumable task IDs | Retrieval starts only after an explicit POST; a failed subset is left missing instead of expanding to a broad tile download |
| ECOSTRESS LST/ET V002 | Selective CMR/COG retrieval, QA and district clipping; irregular dates | Explicit process request; observed overpasses only |
| GAEZ v5 | FAO/IIASA crop-specific raster hooks and metadata validation; no configured layers | Requires a selected crop/scenario layer |
| SRTMGL1 V003 | NASA CMR HGT ZIP selection and clipped district DEM workflow | Explicit process request; Earthdata authentication required |

NASA POWER live access and Earthdata authentication passed the live verification check. The local workspace contains a verified GPM Mysuru summary for 2025-09-20 through 2025-09-26 from seven downloaded Final Run granules; its API reports cached data. MODIS and SMAP also have some local processed summaries, while coverage varies by district and date. A mocked test is not a live NASA test, and local caches are not bundled source data.

## Setup (Windows PowerShell)

    cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"
    ..\.venv\Scripts\Activate.ps1
    Copy-Item .env.example .env
    pip install -r requirements.txt
    uvicorn app:app --reload

API docs: http://127.0.0.1:8000/docs. /recommendations/district accepts district, dates, soil inputs, irrigation, season and priority. /karnataka/boundaries serves the bundled KSRSAC/K-GIS GeoJSON after 31-name, WGS84 bounds, geometry validity and overlap validation. It uses NIC admin2024 only if the local layer is absent or invalid, and labels the source.

## Configuration and Earthdata

Copy .env.example to .env. Never commit credentials. For NASA Earthdata downloads, set `EARTHDATA_TOKEN` (preferred when you have an Earthdata Login token), or set `EARTHDATA_USERNAME` and `EARTHDATA_PASSWORD`. MOD13Q1 AppEEARS retrieval uses the optional `APPEEARS_USERNAME` and `APPEEARS_PASSWORD`; if omitted, it uses the Earthdata username and password above. Tokens and passwords stay backend-only and are never logged or sent to React. The `earthaccess` environment strategy is used with persistence disabled for authenticated spatial-subset workflows; interactive login is disabled.

Optional:

- FIELD_SHIFT_CACHE_DIR: persistent cache root (default backend .cache); successful POWER responses expire after 12 hours, boundaries after 30 days.
- FIELD_SHIFT_PROCESSED_DIR: where processed raster derivatives are written.
- FIELD_SHIFT_DOWNLOAD_DIR: where raw product granules and a download manifest are written.
- Raster variables in .env.example: paths to actual QA-screened GeoTIFFs.

Acquire raw granules:

    python scripts/download_selected_products.py --west 74.0 --south 11.5 --east 78.6 --north 18.5 --start 2026-06-01 --end 2026-10-31 --products gpm,modis,smap --limit 10

Refresh the official K-GIS boundary layer and its provenance record:

    python scripts/download_karnataka_boundaries.py

Process a granule only with its matching product QA companion:

    python scripts/process_satellite_granules.py --product gpm --input downloads\gpm\IMERG_daily.nc4
    python scripts/process_satellite_granules.py --product modis --input downloads\modis\MOD13Q1.hdf
    python scripts/process_satellite_granules.py --product smap --input downloads\smap\SMAP.h5

Process GPM for a chosen district and date range through the API (after setting credentials):

    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/satellite/gpm/process?district=Gadag&start_date=2025-06-01&end_date=2025-10-31"

Then retrieve daily observations or the cached summary:

    Invoke-RestMethod -Uri "http://127.0.0.1:8000/satellite/gpm/district/Gadag?start_date=2025-06-01&end_date=2025-10-31"

GPM endpoints also include `/satellite/gpm/status` and `/satellite/gpm/metadata`. GPM API acquisition uses CMR granule metadata plus NASA Harmony/HOSS to spatially subset the requested variable and bounding box before transfer; no obsolete on-premises GES DISC URL is hardcoded. The generic multi-product CLI still uses earthaccess for its selected raw-product downloads.

GPM daily product uses the top-level V07 `precipitation` variable, units `mm/day`, fill values masked, and CF scale/offset decoded by xarray. The service also requests `precipitation_cnt` and reports its mean valid half-hour sample count as coverage context; it is not treated as a NASA quality score, and no undocumented count threshold discards precipitation values. Daily district values are cosine-latitude area-weighted means of valid pixel centers inside the Karnataka district polygon. Temporal coverage is valid observed days divided by requested days; spatial coverage is valid in-district weight divided by all in-district weight; missing days/pixels remain missing. The period total sums daily district means, not pixels. Cache key includes product, version, canonical district, dates, and processing version. Each response reports `processed_at_utc`, source files, granule IDs, valid counts, spatial/temporal coverage, and failures.

GPM summaries are reported as informational evidence and are excluded from crop and rotation scoring. The recommendation route removes GPM period values and configured seasonal GPM rasters from its scoring inputs because catalogue crop-water needs are indicative and a requested period total is not necessarily a full growing-season water budget. NASA POWER remains the rainfall input to the prototype score. POWER and GPM remain separate in the dashboard; their differences do not constitute validation.

## Model and limits

data/crops.json says its crop water, temperature, pH and season values are indicative prototype parameters. No verified Karnataka crop-specific agronomy threshold references are embedded, so the model has not been scientifically validated and does not claim those values are sourced recommendations. Scoring reports feature evidence coverage separately from model validity, omits missing satellite values, and makes no synthetic irrigation-to-rainfall conversion. Soil type is captured but not scored because there are no sourced soil compatibility rules. Rotation family and legume logic is heuristic, not an agronomic validation.

Responses and UI label rankings: “Prototype decision-support recommendation — requires local agronomist verification.” Rainfall is the accumulated total across the requested period, not an annual value unless the period covers a year. SMAP is surface soil moisture, not root-zone moisture. ECOSTRESS LST is not 2-m air temperature.

## District boundary provenance and terms

The bundled 31-polygon map came from the Karnataka Government KSRSAC/K-GIS District Boundaries Shapefile, portal version KSRSAC/KGIS/GoK-1.0 (portal last updated 2026-04-21). Source CRS EPSG:32643 was transformed to EPSG:4326. Names including Bengaluru South/Ramanagara, Kalaburgi/Kalaburagi and Kolara/Kolar were normalized. The validator confirms 31 unique expected names, Vijayanagara, valid Polygon/MultiPolygon geometries, Karnataka bounds and no pairwise positive-area overlaps. Provenance and source archive SHA-256 are in data/karnataka_districts_provenance.json.

KSRSAC says its map data are representational and need validation, are not for legal use, and are not for commercial use. Obtain authorization and revalidate before deployment or redistribution. The NWIC/SOI portal resource inspected as an alternate has only 30 Karnataka polygons and omits Vijayanagara, so it is not used.

## Tests and verification

    pytest -q
    python -m compileall -q .
    python scripts/verify_pipeline.py

Mocked tests cover POWER retry/cache, NIC retry and successful-boundary disk fallback, missing measurements, rainfall/irrigation behavior, crop evidence, rotation-family screening and satellite QA functions. verify_pipeline.py makes real POWER and CMR requests, checks Earthdata configuration and probes a running API; its output is a live connectivity check, not inferred from unit tests.

## Primary references

- NASA POWER Daily API: https://power.larc.nasa.gov/docs/services/api/temporal/daily/
- NASA CMR Search API: https://cmr.earthdata.nasa.gov/search/site/docs/search/api.html
- NASA Earthaccess authentication: https://earthaccess.readthedocs.io/en/stable/user/howto/authenticate/
- NASA GPM IMERG products and run latency: https://gpm.nasa.gov/data/imerg
- NASA GPM IMERG V07 FAQ for applications users (variable, units, run guidance): https://gpm.nasa.gov/resources/documents/imerg-v07-faq-applications-users
- NASA GPM IMERG Final daily V07 dataset/DOI: https://doi.org/10.5067/GPM/IMERGDF/DAY/07
- NASA Harmony Python client and GES DISC migration to Earthdata Cloud: https://github.com/nasa/gesdisc-tutorials and https://github.com/nasa/gesdisc-tutorials/blob/main/user-guidance/GES_DISC_Migration_to_Earthdata_Website_and_Earthdata_Cloud.md
- IMERG V07 release notes: https://gpm.nasa.gov/resources/documents/imerg-v07-release-notes
- SMAP SPL3SMP_E V006 guide: https://nsidc.org/data/spl3smp_e/versions/6
- MODIS MOD13Q1 V061: https://lpdaac.usgs.gov/products/mod13q1v061/

## District MODIS NDVI and SMAP soil moisture API

MODIS/SMAP retrieval is separate from GPM and NASA POWER. `GET` endpoints read a previously processed local summary and never start a download. Start retrieval explicitly with `POST`; FastAPI queues that work in a background task. Earthdata credentials stay in the backend environment (`EARTHDATA_TOKEN` or `EARTHDATA_USERNAME` + `EARTHDATA_PASSWORD`).

## Satellite transfer characteristics

| Product | Original granule size observed in this workspace | Server-side options | Current backend transfer |
| --- | ---: | --- | --- |
| GPM IMERG Final daily V07 | About 31-33 MB per global daily NetCDF granule in the local archive | Harmony spatial bbox, dates and variable selection; Earthdata Cloud | Final stays distinct; Early/Late are never substituted. |
| SMAP SPL3SMP_E V006 | About 699 MB per global daily HDF5 granule in the old archive | NSIDC Harmony spatial, temporal and parameter subsetting | New district workflow downloads only requested subsets; no full-granule fallback. |
| MODIS MOD13Q1 V061 | About 162-170 MB per global tile granule in the old archive | AppEEARS area/date/layer subset with native MODIS projection | Requests selected district geometry, composite dates, NDVI and both QA layers. |
| SRTMGL1 V003 | HGT ZIPs on 1-degree tile grid | CMR bbox, authenticated NASA DAAC download | Fetches intersecting tiles only, validates them and clips the district DEM. |
| ECOSTRESS LST/ET V002 | ~70 m tiled COGs, irregular observation dates | CMR bbox/date discovery, selected COG variables | Downloads only selected granule layers; QA then district clipping. LST tiled COG is float Kelvin and converted to Celsius; ET unit comes from source metadata. |

The SMAP cache entries already present are preserved. No stored original granules are removed automatically.

MOD13Q1 requests selected Karnataka geometry, composite dates and NDVI plus both QA layers in native projection. It validates fills and the shared pixel lattice. AppEEARS task IDs resume after worker timeouts to avoid duplicate submissions. Failed subsets remain missing; the workflow does not expand them to a broad tile download. HDF4 conversion for existing tiles needs HDF4-enabled GDAL (`FIELD_SHIFT_GDALINFO`, `FIELD_SHIFT_GDAL_TRANSLATE`, or OSGeo4W); this machine currently lacks `gdalinfo.exe`.
The controlled 2025-09-14 Mysuru comparison found exact in-district raw pixel values for all three layers and identical district counts, QA counts, and NDVI mean. That validates this product/date/district case only; other dates, districts, and AppEEARS operational conditions are not established by that single comparison.

GPM's 2025-09-20 to 2025-09-26 comparison found that the subset and matching original files have identical precipitation and `precipitation_cnt` values at every shared grid coordinate. The prior 0.359 mm difference came from rasterizing against a global affine transform whose float32 coordinate rounding accumulated across the longitude axis, changing the center-in-polygon mask from 52 to 50 cells. GPM statistics now crop coordinate axes to the district bounds before building the affine transform. Reprocessing the same seven files with that local transform gives 17.912 mm from both source forms. The processing-version cache key was advanced; old summaries remain preserved but will not be reused as current-version results.

```text
GET  /satellite/indices/status
GET  /satellite/modis/metadata
GET  /satellite/smap/metadata
GET  /satellite/modis/district/{district}/timeseries?start_date=2025-07-01&end_date=2025-07-31
GET  /satellite/smap/district/{district}/timeseries?start_date=2025-07-01&end_date=2025-07-31
GET  /satellite/{modis|smap}/process-status?district=Mysuru&start_date=2025-07-01&end_date=2025-07-31
POST /satellite/{modis|smap}/process?district=Mysuru&start_date=2025-07-01&end_date=2025-07-31
```

Responses contain the product/version/provider, requested period, observed dates, district statistics, per-date valid pixel counts and spatial coverage, missing dates, quality rules, granule names, processing time, source/cache status, and any unavailable reason. MOD13Q1 dates are 16-day composite start dates (not daily values); NDVI uses the documented 0.0001 scale. SPL3SMP_E is a daily near-surface retrieval in m³/m³; AM and PM are retained separately in each observation, and the summary does not represent root-zone moisture.

Only product-quality-screened pixels are summarized. MODIS uses the shared strict `modis_vi_scale_and_mask` rule and requires SummaryQA class 0. SMAP uses the shared retrieval quality/success mask and NSIDC recommended flag values 0 or 8. Incomplete temporal coverage is kept visible; null observations are never replaced by zero. The summaries are decision-support context only and do not alter the existing crop suitability or rotation scores.
- NWIC district boundary dataset: https://nwdp.nwic.gov.in/dataset/district-boundary
- Karnataka KSRSAC/K-GIS district boundaries and terms: https://kgis.ksrsac.in/kgis/downloads.aspx
- Survey of India vector catalog: https://www.surveyofindia.gov.in/UserFiles/files/Vector%20Data%20Catalog%202025%281%29.pdf
- Karnataka crop parameters: not sourced/validated in this prototype; consult UAS/KVK package-of-practices and field soil tests before use.

## Selective acquisition operations

All new acquisitions use `FIELD_SHIFT_CACHE_DIR` (default `.cache`). GET routes read cache only; processing POST routes start retrieval. The GPM availability route only queries CMR.

```text
GET  /satellite/gpm/runs/availability?west=74&south=11.5&east=78.6&north=18.5&start=2026-06-01&end=2026-10-31
POST /satellite/ecostress/{lst|et}/district/{district}/process?start_date=2026-06-01&end_date=2026-10-31&max_granules=40
GET  /satellite/ecostress/{lst|et}/district/{district}/timeseries?start_date=2026-06-01&end_date=2026-10-31
POST /satellite/srtm/district/{district}/process
```

ECOSTRESS and SRTM require `EARTHDATA_TOKEN` or `EARTHDATA_USERNAME` plus `EARTHDATA_PASSWORD`. MODIS AppEEARS prefers `APPEEARS_USERNAME` and `APPEEARS_PASSWORD`. SMAP and GPM Harmony use Earthdata credentials. NASA POWER needs no Earthdata login. GAEZ is FAO/IIASA data; select a crop and scenario before adding a layer.

Inspect cache sizes with `python scripts/cache_manager.py inspect`. `python scripts/cache_manager.py cleanup-incomplete` is a dry run unless `--confirm` is supplied; it only targets `.part`, `.part.zip`, `partial_*`, or `.partial.` transfer files. No automatic cleanup runs during processing. GET routes do not retrieve deleted data; retrieval requires an explicit process request.

For one district, `python scripts/acquire_srtm_district.py --district Dharwad` runs SRTM using the same Earthdata credentials and cache rules.
