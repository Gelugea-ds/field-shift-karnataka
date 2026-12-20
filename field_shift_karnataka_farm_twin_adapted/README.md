# Field Shift — Karnataka crop decision support

Field Shift remains the existing React/Vite frontend plus FastAPI backend. It is a prototype, not validated agronomic advice. Measurements, local boundaries, sample/demo values and unavailability are labeled explicitly.

## Project folders

- Backend: field_shift_correct_backend
- Frontend: `D:\nasa\fieldshift_integrated_frontend\fieldshift_work`
- Vite proxies /api to http://127.0.0.1:8000.

## Start the application (Windows PowerShell)

Terminal 1:

    cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"
    ..\.venv\Scripts\Activate.ps1
    uvicorn app:app --reload --host 127.0.0.1 --port 8000

Terminal 2:

    cd "D:\nasa\fieldshift_integrated_frontend\fieldshift_work"
    npm install
    npm run dev

Health/API docs: http://127.0.0.1:8000/health and http://127.0.0.1:8000/docs.

## Data and provenance status

- NASA POWER Daily API remains operational for live climate queries with a 12-hour successful-response cache. District climate is coarse grid-cell sampling, not station observations.
- GPM IMERG Final V07 has a backend acquisition pipeline, district statistics, processed-summary cache, API endpoints, and Climate Intelligence cards/charts. It is informational evidence and does not affect crop or rotation rankings because the seasonal crop-water catalogue values are not locally validated. The workspace has a processed Mysuru 2025-09-20 through 2025-09-26 Final Run cache from seven locally downloaded granules (100% temporal and spatial coverage; 17.912 mm district-period total). This is cached data, not a new live download in the current verification run. Early/Late data are never substituted.
- SMAP, MODIS, ECOSTRESS, SRTM and GAEZ have discovery/download/processing or raster sampling support but no actual processed datasets are bundled.
- The frontend no longer uses its old illustrative monthly charts or static district climate/crop facts. It has unavailable states until corresponding measurements exist.
- The local KSRSAC/K-GIS district layer contains all 31 expected names, including Vijayanagara, and passed geometry, WGS84 extent and overlap checks. Recommendations and map requests use it first; NIC admin2024 is a retried, timeout-bounded fallback.
- KSRSAC's portal says the map is representational, requires validation, is not for legal use, and may not be used commercially. Obtain authorization and revalidate before broader/public/commercial distribution. Provenance is in backend data/karnataka_districts_provenance.json.
- The NWIC/Survey of India alternate inspected here had 30 Karnataka polygons and omitted Vijayanagara, so it was rejected. The former frontend 30-feature 2011 file is no longer used.
- Crop thresholds in data/crops.json are explicitly indicative, not tied to verified Karnataka agronomy sources. Scoring and rotation logic are transparent prototype heuristics and are not scientifically validated. Responses state this and require local agronomist verification.

Configure Earthdata only if acquiring granules: copy backend .env.example to .env and set EARTHDATA_TOKEN, or EARTHDATA_USERNAME and EARTHDATA_PASSWORD. Never place credentials in frontend configuration or version control. NASA POWER does not require Earthdata authentication.

GPM dashboard: choose a district and date range in Climate Intelligence, then select **Fetch / refresh GPM Final data**. The service discovers GPM_3IMERGDF V07 Final granules through CMR and submits NASA Harmony/HOSS requests for the `precipitation` variable and district bounding box before download. It then clips valid 0.1-degree cells to the district polygon, calculates cosine-latitude-weighted means, and caches results by product/version/district/date/processing version. The daily variable is already in mm/day; period total is the sum of daily district means, never a sum across pixels. Retrieval is explicit to avoid unexpectedly requesting a season of granules on page load.

GPM endpoints: `GET /satellite/gpm/status`, `GET /satellite/gpm/metadata`, `GET /satellite/gpm/district/{district}?start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`, `GET /satellite/gpm/district/{district}/timeseries?...`, and `POST /satellite/gpm/process?district=...&start_date=...&end_date=...`.

## Tests and verification

Backend:

    cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"
    python -m compileall -q .
    python -m pytest -q

Frontend:

    cd "D:\nasa\fieldshift_integrated_frontend\fieldshift_work"
    npm run lint
    npm run build

The backend's scripts/verify_pipeline.py performs live POWER/CMR and Earthdata configuration checks, and expects the API to be running for its API smoke check. A mocked unit test is not evidence of live connectivity. Additional architecture, data catalogue, NASA granule processing and limitations are documented in field_shift_correct_backend/README.md and the frontend's INTEGRATION_README.md.
