# Field Shift frontend integration

The existing React/Vite dashboard uses the FastAPI backend via the shared src/api.js client. The map calls GET /karnataka/boundaries; the backend serves the bundled KSRSAC/K-GIS GeoJSON with 31 validated current district names and geometries, including Vijayanagara. NIC admin2024 is a fallback only if the local dataset is missing or invalid. The source layer is gzip-compressed in transit.

## Run locally (Windows PowerShell)

Terminal 1:

    cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"
    ..\.venv\Scripts\Activate.ps1
    uvicorn app:app --reload

Terminal 2:

    cd "D:\nasa\fieldshift_integrated_frontend\fieldshift_work"
    npm install
    npm run dev

Vite proxies /api to http://127.0.0.1:8000. Set VITE_API_BASE_URL and VITE_API_TIMEOUT_MS only when using a different API host or timeout.

The profile submits district, soil type/pH, irrigation, season, priorities, and date range to POST /recommendations/district. Real NASA POWER period aggregates and provenance populate the dashboard. Climate Intelligence separately requests the cached GPM result for the selected district and date range. **Fetch / refresh GPM Final data** calls `POST /satellite/gpm/process`; this is explicit because a season can require many granules and substantial download time/space. Status, error, loading, missing-data, daily-chart, and live/cached states are shown. The chart uses actual daily district observations only. When a profile response and GPM summary share the exact date range, the dashboard compares the two products without combining them.

GPM uses NASA IMERG Final daily V07 (`GPM_3IMERGDF`, DOI `10.5067/GPM/IMERGDF/DAY/07`), variable `precipitation`, native units mm/day. Configure backend-only `EARTHDATA_TOKEN` or `EARTHDATA_USERNAME` + `EARTHDATA_PASSWORD` in the backend `.env`. Credentials never enter the Vite application. The backend discovers granules through CMR, asks NASA Harmony/HOSS for the variable and bounding-box subset, and clips valid grid cells to the selected district; final-run latency means recent dates may not be available. Missing dates are displayed as gaps, not zero.

GPM summaries are displayed as informational evidence and do not affect crop or rotation scores. The backend excludes GPM totals and configured seasonal GPM rasters from scoring because the catalogue water needs are indicative and the requested period may not represent a full growing season. NASA POWER remains the rainfall input to the prototype score. The products stay separate, and their comparison is not ground validation.

No hardcoded rainfall, temperature, NDVI, soil moisture, monthly charts, district crop facts, or rotation plans are presented as observations. MODIS and SMAP cards use only QA-screened backend summaries; local cached summaries cover some districts and periods, so other district/date requests can still be unavailable. ECOSTRESS remains unavailable unless a validated raster is configured.

Returned crop cards show the score, catalogue seasonal water estimate, evidence coverage, risks, and prototype warning. Evidence coverage describes available data, not scientific accuracy. Crop parameter values remain unsourced/indicative prototype entries; all recommendations require local agronomist verification.

The bundled district geometry came from the Karnataka Government KSRSAC/K-GIS portal, transformed from EPSG:32643 to EPSG:4326 and normalized to the backend inventory. The 2025 NWIC/SOI alternate contained 30 Karnataka districts and omitted Vijayanagara, so it was rejected. KSRSAC says its map is representational, must be validated for accuracy, is not for legal purposes, and may not be used commercially; obtain authorization before broader distribution or commercial deployment. The old 30-feature static frontend GeoJSON is no longer used.

## Checks

    npm run lint
    npm run build
# Field Shift Earth and satellite map

The opening CesiumJS scene uses NASA EOSDIS GIBS Terra MODIS corrected-reflectance true-color browse tiles for a daily, global satellite globe. GIBS exposes standard WMTS tiles without a client API key; this layer is a 250 m native-resolution browse product, so it is not meter-scale aerial imagery. The district map uses the same layer and caps native zoom at level 9. Tile availability depends on GIBS's dated mosaic.

For higher-resolution World Imagery, configure `VITE_ARCGIS_API_KEY` in the frontend environment using a scoped ArcGIS Location Platform key authorized for basemap access. Both globe and district map use the current `ibasemaps-api.arcgis.com` World_Imagery MapServer endpoint and retain Esri/source credits. ArcGIS basemap usage is metered by tile or session; Esri currently lists 2 million free basemap tiles per month, then $0.15 per 1,000 tiles, or 1,000 free sessions then $4 per 1,000 sessions. Check the account's current plan and terms before deployment. Never commit a production key.

The Earth intro plays once per browser session and includes skip, reduced-motion handling, and a replay button in the application header. District selection flies Leaflet to the selected GeoJSON feature; the map also has a Karnataka reset and fullscreen control. The locally bundled boundary collection is fetched from the existing backend API, preserving its validation/source metadata. NASA metric cards continue to use the existing backend routes and show unavailable states where the backend has no observations.
