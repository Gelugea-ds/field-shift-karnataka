# 🌍 FIELD SHIFT — Earth to Farm · Karnataka

<p align="center">
  <strong>Interactive Agricultural Intelligence & Climate Visualization Platform</strong>
</p>

<p align="center">
  Explore Karnataka through an interactive 3D Earth experience, district-level geographic visualization, climate intelligence, and prototype crop decision support.
</p>

<p align="center">
  <a href="https://gelugea-ds.github.io/field-shift-karnataka/">
    <strong>🚀 Explore Live Application</strong>
  </a>
  &nbsp; · &nbsp;
  <a href="https://field-shift-karnataka.onrender.com/docs">
    <strong>⚡ Backend API</strong>
  </a>
</p>

---

## 🌎 Project Overview

**Field Shift** is an interactive agricultural intelligence platform developed to explore how NASA Earth observation and climate data can support agricultural decision-making across Karnataka, India.

The frontend provides a visual interface where users can explore Karnataka's districts, inspect available climate information, access satellite-derived precipitation insights, and view prototype crop decision-support results.

Built using **React, Vite, Tailwind CSS, and CesiumJS**, the application combines an Earth-inspired visual experience with a district-focused agricultural dashboard.

> **Project status:** Research and demonstration prototype. Crop suitability and crop rotation outputs are indicative decision-support scores, not scientifically validated agronomic recommendations.

---

## ✨ Key Features

### 🌍 1. Interactive 3D Earth Experience

- Earth-inspired landing experience.
- 3D globe visualization powered by CesiumJS.
- Geographic exploration of Karnataka.
- Smooth transition from the global Earth view to regional agricultural information.

### 🗺️ 2. Karnataka District Explorer

- Explore Karnataka through an interactive geographic map.
- Supports all 31 expected district names.
- District selection and map focus.
- District boundary visualization.
- Geographic information integrated through the backend API.

### 🌦️ 3. Climate Intelligence Dashboard

Explore available climate and satellite-derived information through the dashboard.

- NASA POWER climate information.
- GPM IMERG Final V07 precipitation insights.
- District-level precipitation summaries.
- Time-series visualization where data is available.
- Clear unavailable states when measurements are missing.

### 🌱 4. Crop Decision Support

The interface presents prototype crop suitability and crop rotation results supplied by the backend.

- Crop suitability rankings.
- Crop comparison.
- Rotation insights.
- Indicative decision-support scores.
- Clear scientific limitations.

These outputs are not verified agronomic prescriptions.

### 🛰️ 5. Satellite Data Visualization

Designed to connect satellite and Earth observation information from:

| Dataset | Intended use |
|---|---|
| NASA POWER | Climate information |
| GPM IMERG Final V07 | Precipitation |
| SMAP | Soil moisture |
| MODIS | Vegetation and land observations |
| ECOSTRESS | Land surface temperature |
| SRTM | Terrain and elevation |
| FAO/IIASA GAEZ | Agricultural suitability reference |

Dataset integration status varies. Some sources have processing support but no processed datasets are currently bundled.

---

## 🖥️ Technology Stack

| Technology | Purpose |
|---|---|
| React | Component-based user interface |
| Vite | Development server and build tool |
| Tailwind CSS | Responsive styling |
| CesiumJS | 3D Earth and geographic visualization |
| JavaScript | Frontend application logic |
| REST API | Backend communication |
| GitHub Pages | Frontend hosting |

---

## 🏗️ Frontend Architecture

```mermaid
flowchart TD
    A[User] --> B[React Application]

    B --> C[Landing / Earth Experience]
    B --> D[Karnataka District Explorer]
    B --> E[Climate Intelligence]
    B --> F[Crop Decision Support]

    C --> G[CesiumJS]
    D --> H[District Map Layer]

    E --> I[API Integration]
    F --> I

    I --> J[FastAPI Backend]

    J --> K[NASA POWER]
    J --> L[GPM IMERG Final]
    J --> M[Crop Suitability Engine]
    J --> N[District Services]

    K --> O[Dashboard Results]
    L --> O
    M --> O
    N --> O
```

---

## 📁 Project Structure

```text
fieldshift_work/
│
├── public/
│   ├── ...
│   └── karnataka-districts.geojson
│
├── src/
│   ├── api.js
│   ├── ...
│   ├── components/
│   ├── pages/
│   ├── data/
│   └── ...
│
├── index.html
├── package.json
├── package-lock.json
├── vite.config.js
├── .env.example
├── .env.production
└── README.md
```

*This is a representative structure. Refer to the actual source directory for the complete component and asset organization.*

---

## ⚙️ Run Locally

### Prerequisites

- Node.js 20 or later
- npm
- Git
- Python environment for the FastAPI backend

### Step 1 — Clone the repository

```powershell
git clone https://github.com/Gelugea-ds/field-shift-karnataka.git
```

### Step 2 — Navigate to the frontend

```powershell
cd fieldshift_integrated_frontend/fieldshift_work
```

If you already have the project locally:

```powershell
cd "D:\nasa\fieldshift_integrated_frontend\fieldshift_work"
```

### Step 3 — Install dependencies

```powershell
npm install
```

### Step 4 — Start the development server

```powershell
npm run dev
```

Open the local address displayed by Vite, normally:

```text
http://localhost:5173
```

### Step 5 — Start the backend

Open another PowerShell terminal:

```powershell
cd "D:\nasa\field_shift_karnataka_farm_twin_adapted\field_shift_correct_backend"

..\.venv\Scripts\Activate.ps1

uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

The frontend development configuration proxies API requests to the local FastAPI server.

---

## 🔗 Backend Integration

The frontend communicates with the FastAPI backend through REST API requests.

**Production API:**

https://field-shift-karnataka.onrender.com

**Swagger documentation:**

https://field-shift-karnataka.onrender.com/docs

**District endpoint:**

https://field-shift-karnataka.onrender.com/karnataka/districts

### Environment configuration

Production API configuration:

```env
VITE_API_BASE_URL=https://field-shift-karnataka.onrender.com
VITE_API_TIMEOUT_MS=120000
```

The development environment uses the Vite proxy to connect to the local backend.

Never put NASA Earthdata credentials or other private API credentials in frontend environment variables.

---

## 🏗️ Build and Verification

### Run lint checks

```powershell
npm run lint
```

### Create production build

```powershell
npm run build
```

The production build is generated in:

```text
dist/
```

### Preview production build locally

```powershell
npm run preview
```

The Vite build configuration includes a Cesium asset-copying step to ensure the required Cesium resources are available in the production output.

---

## 🚀 Deployment

The frontend is deployed using **GitHub Pages**.

<details>
<summary>Deployment information</summary>

**Live application:**

https://gelugea-ds.github.io/field-shift-karnataka/

**GitHub repository:**

https://github.com/Gelugea-ds/field-shift-karnataka

**Build command:**

```powershell
npm run build
```

The Vite configuration uses the GitHub Pages repository base path:

```javascript
base: "/field-shift-karnataka/"
```

The production build is deployed through the GitHub Actions workflow.

</details>

---

## 📊 Data Transparency

Field Shift distinguishes between:

- Live API measurements.
- Previously processed and cached observations.
- Prototype-generated crop scores.
- Demonstration information.
- Unavailable measurements.

The frontend is designed to display unavailable states rather than presenting illustrative values as actual satellite observations.

GPM cached results are not equivalent to a new live acquisition. SMAP, MODIS, ECOSTRESS, SRTM, and GAEZ processing support does not imply that corresponding processed datasets are currently available.

---

## ⚠️ Limitations and Responsible Use

Field Shift is an experimental agricultural decision-support prototype.

- District climate values may represent coarse grid-cell sampling rather than local station observations.
- Satellite observations have spatial, temporal, and processing limitations.
- Some satellite datasets are not yet available as processed statewide data.
- Crop catalogue thresholds are indicative rather than verified Karnataka-specific agronomic thresholds.
- Crop suitability and rotation scores are prototype heuristics, not scientifically validated models.
- District boundaries are representational and subject to the original data provider's licensing and validation requirements.

Always verify local conditions and consult qualified agricultural experts before making real-world farming decisions.

---

## 🔮 Future Enhancements

- Expanded statewide satellite-data coverage.
- More validated soil-moisture and vegetation information.
- Additional climate and historical trend visualizations.
- Improved district-level agricultural analysis.
- Integration of verified Karnataka crop and soil reference data.
- Model validation and uncertainty reporting.
- Enhanced interactive geographic exploration.

---

## 🤝 Related Components

| Component | Resource |
|---|---|
| Frontend | [GitHub Pages](https://gelugea-ds.github.io/field-shift-karnataka/) |
| Backend | [FastAPI on Render](https://field-shift-karnataka.onrender.com) |
| API documentation | [Swagger UI](https://field-shift-karnataka.onrender.com/docs) |
| Source code | [GitHub Repository](https://github.com/Gelugea-ds/field-shift-karnataka) |

---

<p align="center">
  <strong>🌍 FIELD SHIFT</strong><br/>
  <em>EARTH TO FARM · KARNATAKA</em><br/><br/>
  <strong>Connecting Earth observation with agricultural intelligence.</strong>
</p>
