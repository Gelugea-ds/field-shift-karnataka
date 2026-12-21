 <div align="center">

<img src="assets/field-shift-logo.png" width="190" alt="Field Shift Logo">

# FIELD SHIFT

### EARTH TO FARM · KARNATAKA

**SEE YOUR LAND IN A NEW LIGHT.**

An Earth-observation-powered agricultural intelligence platform connecting satellite data, climate insights and smarter farming decisions across Karnataka, India.

<br>

[![LIVE DEMO](https://img.shields.io/badge/🚀_EXPLORE-LIVE_DEMO-00C896?style=for-the-badge)](https://gelugea-ds.github.io/field-shift-karnataka/)
[![API](https://img.shields.io/badge/API-RENDER-7B61FF?style=for-the-badge)](https://field-shift-karnataka.onrender.com/docs)
[![GitHub](https://img.shields.io/badge/SOURCE-GITHUB-FFFFFF?style=for-the-badge&logo=github&logoColor=black)](https://github.com/Gelugea-ds/field-shift-karnataka)

<br>

**31 DISTRICTS · EARTH OBSERVATION · CLIMATE INTELLIGENCE · CROP PLANNING**

</div>

---

<div align="center">

## 🌍 FROM ORBIT TO THE FIELD

</div>

Agriculture is deeply connected to the environment. Temperature, rainfall, soil moisture, vegetation and changing climate conditions all influence agricultural productivity.

But what if we could explore these environmental signals from space and bring them closer to the farmer?

**Field Shift** aims to make that possible.

It is an agricultural intelligence and decision-support platform that integrates Earth observation datasets and geospatial technologies to explore environmental conditions across all 31 districts of Karnataka.

Through an interactive 3D Earth interface and district-level dashboard, users can explore geographical information, satellite observations, climate indicators and prototype agricultural recommendations.

> Turning satellite observations into meaningful agricultural insights.

---

## 🚀 EXPERIENCE FIELD SHIFT

<div align="center">

### Explore Karnataka from space.

<a href="https://gelugea-ds.github.io/field-shift-karnataka/">
<img src="assets/field-shift-preview.gif" width="100%" alt="Field Shift interactive Earth experience">
</a>

*Click the preview to explore the live application.*

</div>

---

## ✨ WHAT MAKES FIELD SHIFT DIFFERENT?

| Feature | What it does |
|---|---|
| 🌎 Interactive 3D Earth | Explore Earth through a CesiumJS-powered globe. |
| 🗺️ Karnataka District Explorer | Navigate and explore all 31 districts. |
| 🛰️ Satellite Data Integration | Connect multiple Earth observation datasets. |
| 🌦️ Climate Intelligence | Explore available temperature and precipitation information. |
| 🌱 Environmental Monitoring | Investigate soil moisture, vegetation and land-surface indicators where data is available. |
| 🌾 Crop Recommendations | Generate prototype district-level crop suitability insights. |
| 🔄 Crop Rotation Planner | Explore potential crop rotation strategies. |
| 👨‍🌾 Farmer Profile | Organize farmer and farm-related information. |
| 📊 Interactive Dashboard | Present geographical and environmental information visually. |

---

## 🛰️ POWERED BY EARTH OBSERVATION

Field Shift integrates or is designed to work with multiple environmental datasets.

| Mission / Dataset | Organization | Application |
|---|---|---|
| NASA POWER | NASA | Meteorological and solar observations |
| GPM IMERG | NASA | Precipitation observations |
| SMAP | NASA | Surface soil moisture |
| MODIS | NASA | Vegetation and land-surface observations |
| ECOSTRESS | NASA | Land surface temperature and evapotranspiration |
| SRTM | NASA / USGS | Elevation and terrain information |
| GAEZ v5 | FAO / IIASA | Agricultural suitability reference framework |

**Data integrity matters:** Dataset availability depends on product, date, processing status and geographical coverage. Missing observations are not treated as actual measurements. GAEZ is an FAO/IIASA dataset, not a NASA mission.

---

## 🗺️ EXPLORE KARNATAKA

The platform provides a district-oriented geographical exploration experience covering Karnataka.

Users can:

- Browse the district directory.
- Select individual districts.
- Explore district geographical boundaries.
- Focus the map on a selected location.
- Inspect available environmental indicators.
- Navigate between agricultural intelligence modules.

<div align="center">

**ONE STATE. 31 DISTRICTS. A NEW PERSPECTIVE.**

</div>

---

## 🧠 HOW THE SYSTEM WORKS

```mermaid
flowchart TD
    A["🌍 Earth Observation Data"] --> B["NASA / Satellite Datasets"]
    B --> C["FastAPI Backend"]
    C --> D["Data Processing & API Layer"]
    D --> E["REST API"]
    E --> F["React Frontend"]
    F --> G["CesiumJS Earth Visualization"]
    F --> H["Karnataka District Explorer"]
    F --> I["Climate Intelligence"]
    F --> J["Crop Rotation & Recommendations"]
```

The backend manages API endpoints, data access and processing. The frontend communicates with the backend to present geographical and agricultural information through an interactive interface.

---

## 🛠️ TECHNOLOGY STACK

<div align="center">

### Frontend

![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)
![Vite](https://img.shields.io/badge/Vite-646CFF?style=for-the-badge&logo=vite&logoColor=white)
![Tailwind CSS](https://img.shields.io/badge/Tailwind_CSS-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white)
![CesiumJS](https://img.shields.io/badge/CesiumJS-0D1B2A?style=for-the-badge)

### Backend

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![NumPy](https://img.shields.io/badge/NumPy-013243?style=for-the-badge&logo=numpy&logoColor=white)
![Pandas](https://img.shields.io/badge/Pandas-150458?style=for-the-badge&logo=pandas&logoColor=white)

### Deployment and Tools

![GitHub Pages](https://img.shields.io/badge/GitHub_Pages-222222?style=for-the-badge&logo=githubpages&logoColor=white)
![Render](https://img.shields.io/badge/Render-000000?style=for-the-badge&logo=render&logoColor=white)
![Git](https://img.shields.io/badge/Git-F05032?style=for-the-badge&logo=git&logoColor=white)

</div>

---

## 🏗️ PROJECT STRUCTURE

```text
field-shift-karnataka/
│
├── assets/
│   ├── field-shift-logo.png
│   └── field-shift-preview.gif
│
├── field_shift_karnataka_farm_twin_adapted/
│   └── field_shift_correct_backend/
│       ├── app.py
│       ├── reports/
│       └── ...
│
├── fieldshift_integrated_frontend/
│   └── fieldshift_work/
│       ├── public/
│       ├── src/
│       ├── package.json
│       ├── vite.config.js
│       └── ...
│
└── README.md
```

---

## ⚙️ RUN LOCALLY

Want to explore the project on your own machine?

Follow these steps.

### Requirements

- Python 3.10 or later
- Node.js 20 or later
- npm
- Git

### 1. Clone the repository

```bash
git clone https://github.com/Gelugea-ds/field-shift-karnataka.git
cd field-shift-karnataka
```

### 2. Start the backend

Open a terminal:

```powershell
cd field_shift_karnataka_farm_twin_adapted/field_shift_correct_backend

python -m venv ../.venv

../.venv/Scripts/Activate.ps1

pip install -r requirements.txt

python -m uvicorn app:app --reload --host 127.0.0.1 --port 8000
```

Backend API documentation:

http://127.0.0.1:8000/docs

### 3. Start the frontend

Open another terminal:

```powershell
cd fieldshift_integrated_frontend/fieldshift_work

npm install

npm run dev
```

Open the local application:

http://localhost:5173

The frontend uses the local Vite API proxy during development.

---

## 🌐 LIVE DEPLOYMENT

| Component | Platform | Link |
|---|---|---|
| Frontend | GitHub Pages | [Launch Field Shift](https://gelugea-ds.github.io/field-shift-karnataka/) |
| Backend | Render | [Backend API](https://field-shift-karnataka.onrender.com/docs) |
| Source Code | GitHub | [Repository](https://github.com/Gelugea-ds/field-shift-karnataka) |

**Deployment note:** The free Render backend may spin down after inactivity, resulting in a delay when the first request wakes it up. Its availability also depends on the hosting service.

---

## 🔬 RESEARCH AND SCIENTIFIC LIMITATIONS

Field Shift is an academic and research-oriented prototype.

- Satellite datasets have different spatial and temporal resolutions.
- Some datasets may have incomplete coverage or missing observations.
- Certain satellite processing workflows are not yet fully configured for statewide operational use.
- Crop suitability and crop rotation recommendations use prototype heuristics and have not been scientifically validated as agricultural prescriptions.
- Agricultural decisions should be verified using local soil information, field observations and qualified agricultural expertise.

The platform is intended to demonstrate the potential of integrating Earth observation, geospatial analysis and agricultural decision support.

---

## 🎯 OUR VISION

We believe that Earth observation technology can help make agricultural information more accessible.

Our vision is to connect satellite intelligence with local agricultural needs, helping users understand their environment and explore more informed farming strategies.

**Because smarter farming begins with understanding the land.**

---

## 👥 PROJECT INFORMATION

| Detail | Information |
|---|---|
| Project Name | Field Shift – Adapting Farms with NASA Data |
| Domain | Agriculture, Remote Sensing and Geospatial Intelligence |
| Geographical Focus | Karnataka, India |
| Project Type | Academic / Research Prototype |
| Frontend | React + CesiumJS |
| Backend | Python + FastAPI |

---

<div align="center">

# 🌍 FIELD SHIFT

### From Orbit to the Field.

**Exploring Earth. Understanding Agriculture. Shaping a Smarter Future.**

<br>

[![Explore Now](https://img.shields.io/badge/🚀_EXPLORE_FIELD_SHIFT-Launch_Application-00C896?style=for-the-badge)](https://gelugea-ds.github.io/field-shift-karnataka/)

<br>

Made with ❤️ for smarter and more sustainable agriculture.

</div>
