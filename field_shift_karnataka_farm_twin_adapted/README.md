# 🌍 FIELD SHIFT — Karnataka Agricultural Intelligence Backend

<p align="center">
  <strong>NASA Earth Observation · Climate Intelligence · Crop Decision Support</strong>
</p>

<p align="center">
  A FastAPI-powered backend for exploring climate observations, satellite-derived evidence, district boundaries, and prototype crop decision-support insights across Karnataka, India.
</p>

---

## 1. Overview

**Field Shift** is a Karnataka-focused agricultural intelligence platform designed to help explore how climate and Earth observation data can support agricultural decision-making.

This repository contains the backend services responsible for:

- Providing Karnataka district information and geographic boundaries.
- Retrieving climate information through the NASA POWER API.
- Acquiring and processing GPM IMERG Final precipitation data.
- Supporting satellite-data discovery, processing, and raster sampling workflows.
- Generating transparent prototype crop-suitability and crop-rotation scores.
- Exposing structured REST APIs for the React frontend.

The backend is built with **Python and FastAPI** and is designed to distinguish measured observations, cached results, demonstration data, and unavailable datasets.

> **Important:** Field Shift is a research and demonstration prototype. Its crop recommendations and rotation scores are not scientifically validated agronomic advice. Results must be reviewed by qualified local agricultural experts before practical use.

---

## 2. Backend Technology Stack

| Component | Technology |
|---|---|
| Backend framework | FastAPI |
| Programming language | Python |
| API server | Uvicorn |
| Data processing | NumPy, Pandas |
| Geospatial processing | GeoPandas, Shapely, Rasterio |
| Scientific raster support | Xarray and related geospatial libraries |
| Climate data | NASA POWER |
| Precipitation data | GPM IMERG Final V07 |
| Satellite data support | SMAP, MODIS, ECOSTRESS |
| Terrain data support | SRTM |
| Agricultural reference support | FAO/IIASA GAEZ |
| API documentation | Swagger UI / OpenAPI |
| Deployment | Render |

*The availability of a processing library or integration pipeline does not mean that corresponding satellite datasets are already downloaded or processed.*

---

## 3. Project Structure

```text
field_shift_correct_backend/
│
├── app.py
│
├── data/
│   ├── karnataka_districts_provenance.json
│   ├── crops.json
│   └── ...
│
├── scripts/
│   └── verify_pipeline.py
│
├── ...
│
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

The project also contains supporting modules for climate retrieval, satellite processing, geospatial operations, crop suitability, and rotation analysis.

The exact module layout may evolve as the backend develops.

---

## 4. System Architecture

```mermaid
flowchart TD
    A[React + Vite Frontend] --> B[FastAPI REST API]

    B --> C[Karnataka District Services]
    B --> D[NASA POWER Integration]
    B --> E[GPM IMERG Final Pipeline]
    B --> F[Satellite Data Services]
    B --> G[Crop Decision Engine]

    D --> H[NASA POWER API]
    E --> I[NASA CMR / Harmony]
    I --> J[GPM IMERG Final V07 Granules]

    F --> K[SMAP / MODIS / ECOSTRESS]
    F --> L[SRTM / GAEZ]

    C --> M[District Boundaries]
    E --> N[Precipitation Processing and Cache]
    G --> O[Prototype Suitability and Rotation Scores]

    M --> P[API Responses]
    H --> P
    N --> P
    O --> P
```

### Request flow

1. The frontend sends a request to a backend API endpoint.
2. FastAPI validates the request and routes it to the appropriate service.
3. The relevant data source, local dataset, or processing module is accessed.
4. Available measurements are processed or retrieved from cache.
5. The backend returns structured JSON responses.
6. The frontend displays the result with its relevant availability and provenance status.

---

## 5. Data Sources and Integration Status

Field Shift is designed to work with multiple Earth observation and agricultural data sources.

| Data source | Intended application | Current status |
|---|---|---|
| NASA POWER | Daily climate information | Operational API integration |
| GPM IMERG Final V07 | Satellite precipitation | Acquisition and processing pipeline implemented |
| SMAP | Soil moisture | Processing support; no bundled processed dataset |
| MODIS | Vegetation and land observations | Processing support; no bundled processed dataset |
| ECOSTRESS | Land surface temperature | Processing support; no bundled processed dataset |
| SRTM | Elevation and terrain | Raster sampling support; no bundled processed dataset |
| FAO/IIASA GAEZ | Agricultural suitability reference | Integration support; no bundled validated raster dataset |

### NASA POWER

NASA POWER provides climate information through its Daily API.

The backend supports live climate queries and a 12-hour cache for successful responses.

**Data interpretation:**

- District-level climate values use coarse grid-cell sampling.
- They should not be interpreted as measurements from local weather stations.
- The spatial resolution and limitations of the source must be considered when interpreting results.

### GPM IMERG Final V07

The backend includes a precipitation acquisition and processing workflow based on the GPM IMERG Final product.

The processing workflow includes:

1. Discovering available granules through NASA's Common Metadata Repository (CMR).
2. Submitting NASA Harmony/HOSS requests for the precipitation variable and district bounding box.
3. Acquiring the requested GPM Final granules.
4. Clipping valid precipitation cells to the selected district polygon.
5. Calculating cosine-latitude-weighted spatial means.
6. Generating district-level daily time series and period summaries.
7. Caching processed results using product, version, district, date, and processing-version information.

**Precipitation calculation**

The daily precipitation variable is already expressed in mm/day.

The period total is calculated by summing daily district means. It is not calculated by summing all raster pixels.

Early and Late IMERG products are not substituted for Final data.

**Existing cached example**

The workspace contains a processed Mysuru district example:

| Property | Value |
|---|---|
| Product | GPM IMERG Final V07 |
| District | Mysuru |
| Period | 20–26 September 2025 |
| Granules | 7 locally downloaded granules |
| Temporal coverage | 100% |
| Spatial coverage | 100% |
| Period precipitation total | 17.912 mm |

This is a locally processed cached example, not evidence of a new live acquisition during every verification run.

---

## 6. API Endpoints

The backend exposes REST endpoints through FastAPI.

### General

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/health` | Backend health check |
| GET | `/docs` | Interactive Swagger API documentation |
| GET | `/openapi.json` | OpenAPI specification |

### Karnataka district services

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/karnataka/districts` | Retrieve Karnataka district information |

The local KSRSAC/K-GIS district layer contains all 31 expected district names, including Vijayanagara.

The backend uses this layer first for district and map-related operations. NIC administrative boundaries are retained as a timeout-bounded fallback.

**Boundary limitations:** The KSRSAC portal identifies its map as representational and requiring validation. It is not intended for legal use and has commercial-use restrictions. Authorization and independent validation are necessary before broader public or commercial distribution.

### GPM precipitation services

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/satellite/gpm/status` | Check GPM pipeline status |
| GET | `/satellite/gpm/metadata` | Retrieve GPM product metadata |
| GET | `/satellite/gpm/district/{district}` | Retrieve district precipitation summary |
| GET | `/satellite/gpm/district/{district}/timeseries` | Retrieve district precipitation time series |
| POST | `/satellite/gpm/process` | Request GPM acquisition and processing |

Example district request:

```http
GET /satellite/gpm/district/Mysuru?start_date=2025-09-20&end_date=2025-09-26
```

Example time-series request:

```http
GET /satellite/gpm/district/Mysuru/timeseries?start_date=2025-09-20&end_date=2025-09-26
```

Example processing request:

```http
POST /satellite/gpm/process?district=Mysuru&start_date=2025-09-20&end_date=2025-09-26
```

Refer to `/docs` for the exact request parameters, response schemas, and available endpoints.

---

## 7. Running the Backend Locally

### Prerequisites

- Python 3.10 or later
- pip
- Windows PowerShell
- Git

### Step 1 — Navigate to the backend

```powershell
cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"
```

### Step 2 — Activate the virtual environment

```powershell
..\.venv\Scripts\Activate.ps1
```

If the virtual environment does not exist, create it from the parent backend directory:

```powershell
python -m venv ..\.venv
```

Then activate it:

```powershell
..\.venv\Scripts\Activate.ps1
```

### Step 3 — Install dependencies

```powershell
python -m pip install -r requirements.txt
```

### Step 4 — Start the FastAPI server

```powershell
uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

### Step 5 — Open the API

| Service | URL |
|---|---|
| Health check | http://127.0.0.1:8000/health |
| Swagger documentation | http://127.0.0.1:8000/docs |
| OpenAPI schema | http://127.0.0.1:8000/openapi.json |
| Karnataka districts | http://127.0.0.1:8000/karnataka/districts |

The backend is now available locally on port `8000`.

---

## 8. Environment Configuration

Most local API operations do not require Earthdata credentials.

Credentials are required only for workflows that acquire protected Earthdata granules.

### Configure Earthdata

Copy the example configuration:

```powershell
Copy-Item .env.example .env
```

Configure either:

```env
EARTHDATA_TOKEN=your_earthdata_token
```

Or:

```env
EARTHDATA_USERNAME=your_username
EARTHDATA_PASSWORD=your_password
```

Use the credentials supported by the configured acquisition workflow.

**Security requirements:**

- Never commit `.env` to GitHub.
- Never place Earthdata credentials in React/Vite frontend variables.
- Never expose access tokens in public logs, screenshots, or API responses.
- Keep `.env.example` limited to placeholder values.

NASA POWER queries do not require Earthdata authentication.

---

## 9. Frontend Integration

The React frontend communicates with the FastAPI backend using HTTP requests.

### Local development

The Vite development server proxies `/api` requests to:

```text
http://127.0.0.1:8000
```

Start the backend first, then run the frontend:

```powershell
cd "D:\nasa\fieldshift_integrated_frontend\fieldshift_work"
npm install
npm run dev
```

### Production backend

The deployed backend is hosted on Render:

**API Base URL**

https://field-shift-karnataka.onrender.com

**Swagger Documentation**

https://field-shift-karnataka.onrender.com/docs

**District API**

https://field-shift-karnataka.onrender.com/karnataka/districts

The production frontend uses its configured API base URL rather than the local development proxy.

---

## 10. Crop Suitability and Rotation Engine

The backend includes a prototype decision-support layer for crop suitability and crop rotation.

Its purpose is to demonstrate how climate and agricultural indicators can be organized into transparent decision-support scores.

The engine uses crop catalogue values and scoring logic to produce prototype rankings.

**Important limitations:**

- Crop thresholds in `data/crops.json` are indicative.
- They are not established as verified Karnataka-specific agronomic thresholds.
- Scoring and rotation logic are prototype heuristics.
- Rankings are not scientifically validated.
- They must not be treated as guaranteed yield predictions or prescriptions.

Local soil testing, agricultural research, irrigation availability, crop calendars, and agronomist review are needed before practical recommendations can be made.

---

## 11. Testing and Verification

Run backend checks from the backend directory.

### Python syntax verification

```powershell
python -m compileall -q .
```

### Automated test suite

```powershell
python -m pytest -q
```

### Pipeline verification

Start the API, then run:

```powershell
python scripts/verify_pipeline.py
```

The verification script performs checks involving live NASA POWER/CMR access and Earthdata configuration, and expects the backend API to be running for its API smoke test.

**Verification guidance:**

- Passing mocked unit tests does not prove live NASA connectivity.
- Cached data does not prove a new satellite acquisition succeeded.
- A successful API health check does not establish that every satellite dataset is available.
- Missing datasets should remain unavailable rather than being represented by fabricated measurements.

---

## 12. Deployment

The backend is deployed using Render.

**Production API:**

https://field-shift-karnataka.onrender.com

**API documentation:**

https://field-shift-karnataka.onrender.com/docs

The service uses the FastAPI application as its backend entry point.

Render's free service may sleep after inactivity, resulting in cold starts and slower initial responses. This should be considered when testing frontend API requests.

---

## 13. Data Integrity and Scientific Responsibility

Field Shift follows an explicit distinction between:

- Live measurements retrieved from external services.
- Previously acquired and locally cached observations.
- Prototype-generated decision-support scores.
- Demonstration or sample information.
- Data that is not yet available.

The backend should not silently replace unavailable observations with illustrative values.

All results should be interpreted with their source, spatial resolution, temporal coverage, processing status, and scientific limitations in mind.

District boundary data must also be used according to the source provider's licensing and usage conditions.

---

## 14. Future Development

Potential development directions include:

- Acquiring and validating statewide SMAP soil-moisture data.
- Processing MODIS vegetation indicators.
- Integrating ECOSTRESS land-surface temperature observations.
- Integrating validated SRTM terrain-derived indicators.
- Incorporating authorized and validated GAEZ agricultural reference data.
- Improving Karnataka-specific crop thresholds with verified agronomic sources.
- Expanding temporal and spatial coverage.
- Adding more rigorous model validation and uncertainty reporting.
- Improving automated pipeline monitoring and data-quality checks.

These are development goals, not claims of completed functionality.

---

## 15. Related Project

**Field Shift — Karnataka Agricultural Intelligence**

The backend works together with the React/Vite frontend to provide an interactive district-level agricultural intelligence experience.

- **Live frontend:** https://gelugea-ds.github.io/field-shift-karnataka/
- **Backend API:** https://field-shift-karnataka.onrender.com
- **API documentation:** https://field-shift-karnataka.onrender.com/docs
- **GitHub repository:** https://github.com/Gelugea-ds/field-shift-karnataka

---

<p align="center">
  <strong>FIELD SHIFT</strong><br/>
  <em>Earth to Farm · Karnataka</em><br/>
  Turning Earth observation data into accessible agricultural intelligence.
</p>
