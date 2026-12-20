# Field Shift ? NASA data availability audit

**Audit date:** 2026-12-20 UTC. **Requested window:** 2026-06-01 through 2026-10-31 inclusive, from the project study-area metadata and district API defaults. **Area:** 31 Karnataka districts.

## District matrix

The attached [31-district availability matrix](karnataka_dataset_availability_matrix_2026-06-01_to_2026-10-31.csv) records per-district status. CMR was queried against each district polygon bounding box for each product and requested date range (155 live granule queries). A ?CMR intersection? is only catalogue evidence that a granule footprint intersects that bbox; especially for ECOSTRESS it does not imply farm-pixel coverage or daily continuity.

| Dataset | Districts with catalogue/source availability |
|---|---:|
| NASA POWER | 31/31 source coverage; live request verified at one Karnataka point |
| GPM IMERG Final V07 | 0/31 |
| MODIS MOD13Q1 V061 | 31/31 |
| SMAP SPL3SMP_E V006 | 31/31; 152/153 dates present regionally (2026-10-18 absent) |
| ECOSTRESS L2T LSTE V002 | 31/31, irregular sampling |
| ECOSTRESS L3T JET V002 | 31/31, irregular sampling |
| GAEZ v5 | Static global layers available from FAO/IIASA; local layers absent |
| SRTMGL1 V003 | Static global coverage; local DEM absent |

## Dataset findings

| Dataset / official identifier | Spatial and temporal coverage | Requested-window finding | Earthdata auth |
|---|---|---|---|
| **NASA POWER Daily Point API** `https://power.larc.nasa.gov/api/temporal/daily/point` (service, no single CMR collection) | Global; meteorology 0.5??0.625?, solar 1?; daily | Live request at 15.5?N, 75.7?E returned all 153 dates and valid precipitation values on all 153. | Not required |
| **GPM IMERG Final** `GPM_3IMERGDF` V07; CMR `C2723754864-GES_DISC`; DOI `10.5067/GPM/IMERGDF/DAY/07` | Global; 0.1? (~10 km); daily; record begins 1998-01-01 | Live CMR collection end is 2025-09-30 and all 31 district searches have zero 2026-window granules. Source archive/catalogue is behind the requested period; this is not just a missing local download. | Required for granule downloads; public CMR metadata. Configured Earthdata login succeeded. |
| **MODIS Terra vegetation indices** `MOD13Q1` V061; CMR `C1748066515-LPCLOUD` | Global sinusoidal tiles, 250 m, 16-day composites; starts 2000-02-18 | CMR returned 10 overlapping composites (start dates 2026-05-25..2026-10-16) and intersections for all 31 districts. The edge composites overlap the full date window. | Required for granule/AppEEARS data access; configured login succeeded. |
| **SMAP enhanced L3** `SPL3SMP_E` V006; CMR `C2938664763-NSIDC_CPRD` | Global/polar EASE-Grid, nominal 9 km, daily since 2015-03-31 | 152 in-window region days; no granule indexed for 2026-10-18. All district bboxes have matches. | Required for downloads; configured login succeeded. |
| **ECOSTRESS LST** `ECO_L2T_LSTE` V002; CMR `C2076090826-LPCLOUD` | ISS tiled product, ~70 m, irregular revisit; collection starts 2018-07-09 | In-window intersections found for every district bbox, but not a daily series. Validate tile, QA and farm footprint before use. | Required; configured login succeeded. |
| **ECOSTRESS ET** `ECO_L3T_JET` V002; CMR `C2076106409-LPCLOUD` | ECOSTRESS tiled ET; nominal 70 m; irregular ISS acquisitions; begins 2018-07-10 | In-window intersections found for every district bbox; not daily-complete. | Required; configured login succeeded. |
| **GAEZ v5** (not NASA; FAO and IIASA) | Global agro-ecological and crop suitability layers; selected mapped outputs 30 arc-seconds (~1 km at equator); layer-specific historical/current/future scenarios and climate normals | Static/scenario suitability, not daily 2026 observations. Choose crop and input/management scenario semantics. | No Earthdata login |
| **SRTM** `SRTMGL1` V003; CMR `C2763266360-LPCLOUD` | Near-global land; 1 arc-second (~30 m); Shuttle acquisition in 2000 | Static elevation baseline, not a time series. | NASA DAAC access uses Earthdata; project helper instead uses OpenTopography and requires its API key. |

## Local inventory and validity

- **POWER:** 54 readable cache JSONs cover 2025-01-01..2025-10-31; none contain the requested 2026 window. Live source and app path work.
- **GPM:** 209 `.nc4` files (~5.6 GB) across district folders, from 2025-05-10..2025-09-30; 19 district summary JSON caches. All 209 files opened successfully with xarray and contain `precipitation` with latitude/longitude coordinates. No 2026 file exists. `partial_*` files are incomplete and excluded.
- **MODIS:** 10 raw 2025 HDF4 files (~1.67 GB), all from tile h25v07; HDF4 signature present. Installed rasterio/GDAL cannot open the raw HDF4, so raw processing is blocked by the current driver build. 45 derived 2025 GeoTIFF subdatasets (~372 MB); one opened successfully (4800?4800, int16, sinusoidal). No 2026 derivative.
- **SMAP:** granule directory is empty; no configured app raster.
- **ECOSTRESS:** no local LST/ET granules or configured processed raster.
- **GAEZ:** `data/gaez_layers.json` and `gaez_metadata.json` are empty per-crop templates; no raster files.
- **SRTM:** no DEM; `SRTM_DEM_RASTER` and `OPENTOPOGRAPHY_API_KEY` unset.
- **Config:** Earthdata token login was actually tested and succeeded; AppEEARS credentials are configured. Credential values are omitted. Optional `*_RASTER` paths for satellite layers are unset.

## Existing integration and diagnosis

- POWER already works live through `nasa/power.py` and recommendation APIs; successful results are cached 12 hours and labelled live/cached.
- CMR discovery/download is wired to `/earthdata/{product_key}/collections`, `/granules`, `/download` and acquisition scripts.
- GPM Final is in the registry and has Harmony/CMR, district processing/cache and `/satellite/gpm/*` routes. Cached responses are labelled cached. 2026 Final granule availability is the blocker.
- MODIS/SMAP/ECOSTRESS have registry entries, acquisition and processing/status routes, but no 2026 processed statewide layers. Raw MODIS requires HDF4-enabled GDAL/rasterio or an AppEEARS subset/export path.
- GAEZ processing accepts crop-specific rasters/metadata but does not fetch FAO/IIASA products. SRTM downloader uses OpenTopography; its key is missing and this helper is not a NASA Earthdata client.

## Download/processing actions and blockers

No bulk download was started. A 31-district MODIS/SMAP/ECOSTRESS acquisition would pull many large tile/swath files, while GPM Final has no indexed requested-window granules. Small live catalogue, authentication and POWER API requests were verified. **No new download is claimed.**

Remaining blockers:

1. Wait for GES DISC CMR to update IMERG Final beyond 2025-09-30; recheck exact requested dates. Late V07 is a different product and must not be silently substituted.
2. Provide an HDF4-capable GDAL/rasterio runtime or use the configured AppEEARS retrieval path for MODIS; then retrieve and QA 2026 composites.
3. Acquire/QA SMAP?s available 152 days and retain 2026-10-18 as missing; configure processed application output.
4. Acquire/QA ECOSTRESS only where actual farm footprints overlap; preserve irregular dates and missingness.
5. Download correct crop-specific FAO/IIASA GAEZ v5 layers and populate paths plus scenario/metadata.
6. Set up SRTMGL1 V003 through NASA Earthdata or configure an OpenTopography key; validate DEM.
7. Point application raster settings at validated processed layers. Do not label cached 2025 data live or fill missing values with zero.

## Official sources

- NASA POWER [service docs](https://power.larc.nasa.gov/docs/services/) and [API](https://power.larc.nasa.gov/api/temporal/daily/point).
- NASA GPM [IMERG directory](https://gpm.nasa.gov/data/directory), [V07 technical docs](https://gpm.nasa.gov/sites/default/files/2023-07/IMERG_TechnicalDocumentation_final_230713.pdf), [CMR](https://cmr.earthdata.nasa.gov/search/collections.json?short_name=GPM_3IMERGDF&version=07).
- LP DAAC [MOD13Q1](https://ladsweb.modaps.eosdis.nasa.gov/missions-and-measurements/products/MOD13Q1); [CMR](https://cmr.earthdata.nasa.gov/search/collections.json?short_name=MOD13Q1&version=061).
- NSIDC [SPL3SMP_E V006](https://nsidc.org/data/spl3smp_e/versions/6); [CMR](https://cmr.earthdata.nasa.gov/search/collections.json?short_name=SPL3SMP_E&version=006).
- NASA [ECOSTRESS documentation](https://ecostress.jpl.nasa.gov/data/atbds-summary-table); CMR collections above.
- FAO [GAEZ](https://www.fao.org/land-water/land/land-governance-and-planning/land-resources-planning-toolbox/detail/global-agro-ecological-zones-%28gaez%29/en), [GAEZ v5 portal](https://gaez.fao.org/), [FAO catalogue](https://data.fao.org/catalog/dataset/gaez-v5-master-config).
- NASA [SRTMGL1 V003](https://data.nasa.gov/dataset/nasa-shuttle-radar-topography-mission-global-1-arc-second-v003-e47e1); [CMR](https://cmr.earthdata.nasa.gov/search/collections.json?short_name=SRTMGL1&version=003).

## Post-audit implementation and verification (2026-12-20)

All 31 Karnataka district representative points were queried live from NASA POWER for 2026-06-01 through 2026-10-31; all returned 153 dates and 153 valid corrected-precipitation values. The district matrix records this verification. IMERG V07 CMR live checks show 153/153 dates for Early and Late, and zero Final granules (Final archive end 2025-09-30). A live one-district SMAP Harmony subset, ECOSTRESS LST subset and two-tile SRTM DEM workflow were retrieved and processed with cache/live distinctions. MODIS AppEEARS remains pending and returned no local files; see [integration results](nasa_data_integration_results_2026-12-20.md) for metrics, exact task state, QA details, and remaining blockers.
