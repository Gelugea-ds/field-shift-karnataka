
import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Map, CloudSun, Sprout, Leaf,
  Search, Droplets, Thermometer, Trees,
  ArrowUpRight, ChevronRight, MapPin, Tractor, RefreshCw,
  CheckCircle2, AlertTriangle, Maximize2, RotateCcw
} from "lucide-react";

import {
  MapContainer, TileLayer, GeoJSON, useMap
} from "react-leaflet";
import * as L from "leaflet";


import "leaflet/dist/leaflet.css";
import "./App.css";

import { districts } from "./data";
import FieldHeader from "./FieldHeader";
import { gibsCredit, gibsTileUrl, resolveGibsDate } from "./imagery";
import { getDistrictRecommendations, getDistrictBoundaries, getGpmDistrict, getGpmProcessStatus, processGpmDistrict,
  getSatelliteTimeseries, getSatelliteProcessStatus, processSatelliteDistrict } from "./api";
const GpmCharts = lazy(() => import("./GpmCharts"));
const SatelliteIndexCharts = lazy(() => import("./SatelliteIndexCharts"));
const EarthIntro = lazy(() => import("./EarthIntro"));
import EarthIntroBoundary from "./EarthIntroBoundary";
import "./index.css";

const norm = (s = "") =>
  s.toLowerCase().replace(/[^a-z]/g, "");
const INTRO_SESSION_KEY = "fieldshift-cinematic-intro-v2";

const introWasCompleted = () => {
  try { return window.sessionStorage.getItem(INTRO_SESSION_KEY) === "yes"; }
  catch { return false; }
};

// The map uses a few older spellings; translate them to the backend's district names.
const canonicalDistrict = (name = "") => {
  const key = norm(name);
  const aliases = {
    bagalkot: "Bagalkote",
    bangalore: "Bengaluru Urban",
    bengaluru: "Bengaluru Urban",
    chamarajanagara: "Chamarajanagar",
  };
  return aliases[key] || name;
};

function getFeatureName(feature) {
  const p = feature.properties || {};
  const keys = [
    "DISTRICT", "District", "district",
    "dtname", "DTNAME", "NAME_2",
    "name", "NAME", "district_n"
  ];

  for (const key of keys) {
    if (p[key]) return String(p[key]);
  }

  return "Unknown district";
}

function sourceLabel(source) {
  if (source === "live_nasa") return "LIVE NASA DATA";
  if (source === "cached_nasa") return "CACHED NASA DATA";
  if (source === "mixed_live_cached_nasa") return "LIVE + CACHED NASA DATA";
  if (source === "local_ksrsac_geojson") return "LOCAL GEOSPATIAL DATA · KSRSAC/K-GIS";
  if (source === "live_nic_boundary") return "LIVE GIS BOUNDARY";
  if (source === "cached_nic_boundary") return "CACHED GIS BOUNDARY";
  return source || "UNAVAILABLE";
}

function latestObservation(result, field, minimumCoverage = null) {
  return [...(result?.observations || [])].reverse().find(row =>
    row[field] != null && (minimumCoverage == null || row.spatial_coverage_percentage >=
      (minimumCoverage === true ? 100 : minimumCoverage))
  ) || null;
}

function latestReliableSmapObservation(result) {
  return latestObservation(result, "soil_moisture_m3_m3",
    result?.minimum_spatial_coverage_percentage ?? 80);
}

function hasLowSpatialCoverage(result, field) {
  const minimumCoverage = result?.product === "MOD13Q1" ? 100 : result?.minimum_spatial_coverage_percentage ?? 80;
  return (result?.observations || []).some(row =>
    (row[field] != null || row.partial_sample_mean_m3_m3 != null) &&
      (row.spatial_coverage_percentage ?? 0) < minimumCoverage
  );
}

const arcgisToken = import.meta.env.VITE_ARCGIS_API_KEY;

function DistrictCamera({ selected, geoData, resetToken, reducedMotion }) {
  const map = useMap();
  const resetRef = useRef(resetToken);
  const previousSelected = useRef(selected);
  const hasInitialView = useRef(false);

  useEffect(() => {
    if (!geoData) return;
    if (!hasInitialView.current) {
      hasInitialView.current = true;
      previousSelected.current = selected;
      map.fitBounds([[11.4, 74.0], [18.5, 78.6]], { padding: [28, 28], maxZoom: 6 });
      return;
    }
    if (previousSelected.current === selected) return;
    previousSelected.current = selected;
    const feature = geoData?.features?.find(item => norm(canonicalDistrict(getFeatureName(item))) === norm(canonicalDistrict(selected)));
    if (!feature) return;
    const bounds = L.geoJSON(feature).getBounds();
    if (reducedMotion) map.fitBounds(bounds, { padding: [42, 42], maxZoom: arcgisToken ? 10 : 8 });
    else map.flyToBounds(bounds, { padding: [42, 42], maxZoom: arcgisToken ? 10 : 8, duration: 1.65 });
  }, [map, selected, geoData, reducedMotion]);

  useEffect(() => {
    if (resetRef.current === resetToken) return;
    resetRef.current = resetToken;
    if (reducedMotion) map.fitBounds([[11.4, 74.0], [18.5, 78.6]], { padding: [28, 28], maxZoom: 6 });
    else map.flyToBounds([[11.4, 74.0], [18.5, 78.6]], { padding: [28, 28], maxZoom: 6, duration: 1.6 });
  }, [map, resetToken, reducedMotion]);

  return null;
}

function KarnatakaMap({ selected, onSelect, geoData, expanded = false, reducedMotion }) {
  const mapWrapRef = useRef(null);
  const [resetToken, setResetToken] = useState(0);
  const [tilesLoading, setTilesLoading] = useState(true);
  const [tileError, setTileError] = useState(false);
  const [imageryDate, setImageryDate] = useState(arcgisToken ? "arcgis" : "");
  const [imageryAttempt, setImageryAttempt] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);

  useEffect(() => {
    if (arcgisToken) return undefined;
    const controller = new AbortController();
    resolveGibsDate(controller.signal).then(date => {
      setImageryDate(date);
      setTileError(false);
      setTilesLoading(false);
    }).catch(error => {
      if (error?.name === "AbortError") return;
      setImageryDate("");
      setTileError(true);
      setTilesLoading(false);
    });
    return () => controller.abort();
  }, [imageryAttempt]);
  const styleFeature = (feature) => {
    const name = getFeatureName(feature);
    const active = norm(canonicalDistrict(name)) === norm(canonicalDistrict(selected));

    return {
      fillColor: active ? "#42ee97" : "#b5f0d2",
      fillOpacity: active ? 0.2 : 0.035,
      color: active ? "#7bffb4" : "#c5ead7",
      weight: active ? 3 : 1.15,
      opacity: active ? 1 : 0.78,
    };
  };

  const onEachFeature = (feature, layer) => {
    const name = getFeatureName(feature);

    layer.bindTooltip(name, {
      sticky: true,
      className: "district-tooltip"
    });

    layer.on({
      click: () => {
        const match = districts.find(
          d => norm(canonicalDistrict(d.name)) === norm(canonicalDistrict(name))
        );

        if (match) onSelect(match.name);
      },
      mouseover: (e) => {
        e.target.setStyle({
          fillColor: "#86efac",
          fillOpacity: 0.22,
          color: "#e2ffed",
          weight: 2.5
        });
      },
      mouseout: (e) => {
        e.target.setStyle(styleFeature(feature));
      }
    });
  };

  const handleFullscreen = async () => {
    if (!document.fullscreenElement) await mapWrapRef.current?.requestFullscreen?.();
    else await document.exitFullscreen?.();
    setIsFullscreen(Boolean(document.fullscreenElement));
  };

  useEffect(() => {
    const update = () => setIsFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    return () => document.removeEventListener("fullscreenchange", update);
  }, []);

  return (
    <div ref={mapWrapRef} className={`satellite-map-wrap ${expanded ? "satellite-map-large" : ""} ${isFullscreen ? "satellite-map-fullscreen" : ""}`}>
      <div className="map-toolbar">
        <span className={`map-imagery-label ${tileError ? "imagery-warning" : ""}`}><span className={tileError ? "" : "status-live"}/> {tileError ? "VECTOR MAP · SATELLITE OFFLINE" : arcgisToken ? "HIGH RES · WORLD IMAGERY" : "NASA SATELLITE · MODIS 250 M"}</span>
        <div className="map-toolbar-actions">
          {tileError && <button title="Retry satellite imagery" aria-label="Retry satellite imagery" onClick={() => { setTileError(false); setTilesLoading(true); setImageryAttempt(value => value + 1); }}><RefreshCw size={14}/><span>Retry imagery</span></button>}
          <button title="Reset view to Karnataka" aria-label="Reset view to Karnataka" onClick={() => setResetToken(value => value + 1)}><RotateCcw size={15}/><span>Karnataka</span></button>
          <button title={isFullscreen ? "Exit fullscreen" : "Expand map"} aria-label={isFullscreen ? "Exit fullscreen" : "Expand map"} onClick={handleFullscreen}><Maximize2 size={15}/></button>
        </div>
      </div>
      {tilesLoading && !tileError && <div className="map-loading"><span className="loading-ring"/> Checking satellite imagery… district map is ready</div>}
      {tileError && <div className="map-tile-error" role="status">Satellite imagery is unavailable. Showing the interactive district map.</div>}
      <MapContainer
        center={[15.3, 76.2]}
        zoom={6}
        minZoom={5}
        maxZoom={arcgisToken ? 18 : 9}
        scrollWheelZoom={true}
        className="h-full w-full"
        zoomControl={true}
      >
        <DistrictCamera selected={selected} geoData={geoData} resetToken={resetToken} reducedMotion={reducedMotion}/>
        {!tileError && (arcgisToken || imageryDate) && <TileLayer
          key={arcgisToken ? `arcgis-imagery-${imageryAttempt}` : `nasa-modis-${imageryDate}-${imageryAttempt}`}
          attribution={arcgisToken ? "Sources: Esri, Maxar, Earthstar Geographics, and the GIS User Community" : gibsCredit}
          url={arcgisToken
            ? `https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?token=${encodeURIComponent(arcgisToken)}`
            : gibsTileUrl(imageryDate)}
          maxNativeZoom={arcgisToken ? 18 : 9}
          maxZoom={arcgisToken ? 18 : 9}
          eventHandlers={{
            loading: () => setTilesLoading(true),
            load: () => { setTilesLoading(false); setTileError(false); },
            tileerror: () => { setTilesLoading(false); setTileError(true); },
          }}
        />}

        {geoData && (
          <GeoJSON
            key={selected}
            data={geoData}
            style={styleFeature}
            onEachFeature={onEachFeature}
          />
        )}
      </MapContainer>
      <div className="map-provider-credit">{arcgisToken ? "Esri World Imagery · usage subject to ArcGIS Location Platform terms" : imageryDate ? `${gibsCredit} · verified tile date ${imageryDate}` : "NASA EOSDIS GIBS · imagery date being checked"}</div>
    </div>
  );
}

function StatCard({ title, value, unit, icon: Icon, color, description }) {
  return (
    <div className="stat-card">
      <div className="flex items-center justify-between">
        <div className={`icon-box ${color}`}>
          <Icon size={21} />
        </div>
        <ArrowUpRight size={17} className="text-gray-400" />
      </div>
      <p className="mt-4 text-sm text-gray-500">{title}</p>
      <h2 className="mt-1 text-2xl font-bold text-gray-900">
        {value}
        <span className="ml-1 text-sm font-medium text-gray-500">
          {unit}
        </span>
      </h2>
      <p className="mt-2 text-xs text-gray-400">{description}</p>
    </div>
  );
}

function DistrictMetric({ label, value, unit, source, series = [] }) {
  const available = value !== null && value !== undefined && value !== "";
  const display = !available ? "Unavailable" : typeof value === "number" ? Number(value).toFixed(2) : value;
  const validSeries = series.filter(Number.isFinite);
  const low = Math.min(...validSeries);
  const high = Math.max(...validSeries);
  const points = validSeries.map((item, index) => {
    const x = validSeries.length > 1 ? 2 + index * 96 / (validSeries.length - 1) : 50;
    const y = high === low ? 12 : 21 - (item - low) / (high - low) * 18;
    return `${x},${y}`;
  }).join(" ");
  return <div className={`district-metric ${available ? "has-observation" : ""}`}>
    <span>{label}</span><strong>{display}{available && unit ? <small> {unit}</small> : null}</strong>{validSeries.length > 1 && <svg className="district-sparkline" viewBox="0 0 100 24" aria-label={`${label} observation trend`} role="img"><polyline points={points}/></svg>}<p>{source}</p>
  </div>;
}

function App() {
  const [showIntro, setShowIntro] = useState(() => !introWasCompleted());
  const [introTransitioning, setIntroTransitioning] = useState(false);
  const [introBoundaryKey, setIntroBoundaryKey] = useState(0);
  const [replayKey, setReplayKey] = useState(0);
  const earthSceneRef = useRef(null);
  const [earthImageryStatus, setEarthImageryStatus] = useState("loading");
  const introTransitionTimer = useRef(null);
  const [reducedMotion, setReducedMotion] = useState(() => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false);
  const [activePage, setActivePage] = useState("District Explorer");
  const [districtCardOpen, setDistrictCardOpen] = useState(true);
  const [selectedName, setSelectedName] = useState("Mysuru");
  const [search, setSearch] = useState("");
  const [geoData, setGeoData] = useState(null);
  const [geoError, setGeoError] = useState("");
  const [farmer, setFarmer] = useState({
    district: "Mysuru",
    soil: "",
    crop: "",
    irrigation: "",
    priority: "Improve soil health"
  });
  const [selectedPlan, setSelectedPlan] = useState(0);
  const [submitted, setSubmitted] = useState(false);
  const [apiLoading, setApiLoading] = useState(false);
  const [apiError, setApiError] = useState("");
  const [apiResult, setApiResult] = useState(null);
  const recommendationRequestId = useRef(0);
  const [soilPh, setSoilPh] = useState("");
  const [season, setSeason] = useState("kharif");
  const [dateStart, setDateStart] = useState("2025-06-01");
  const [dateEnd, setDateEnd] = useState("2025-10-31");
  const [gpmResult, setGpmResult] = useState(null);
  const [gpmDataLoading, setGpmDataLoading] = useState(true);
  const [gpmLoading, setGpmLoading] = useState(false);
  const [gpmError, setGpmError] = useState(null);
  const [gpmProgress, setGpmProgress] = useState(null);
  const [satelliteResults, setSatelliteResults] = useState({ modis: null, smap: null });
  const [satelliteLoading, setSatelliteLoading] = useState({ modis: true, smap: true });
  const [satelliteProcessing, setSatelliteProcessing] = useState({ modis: false, smap: false });
  const [satelliteProgress, setSatelliteProgress] = useState({ modis: null, smap: null });
  const [satelliteErrors, setSatelliteErrors] = useState({ modis: "", smap: "" });

  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReducedMotion(query.matches);
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);

  const finishIntro = useCallback(() => {
    if (!showIntro || introTransitioning) return;
    try { window.sessionStorage.setItem(INTRO_SESSION_KEY, "yes"); } catch { /* session storage can be blocked */ }
    setIntroTransitioning(true);
    introTransitionTimer.current = window.setTimeout(() => {
      setShowIntro(false);
      setIntroTransitioning(false);
      introTransitionTimer.current = null;
    }, reducedMotion ? 30 : 1050);
  }, [showIntro, introTransitioning, reducedMotion]);

  useEffect(() => () => window.clearTimeout(introTransitionTimer.current), []);

  const replayIntro = () => {
    window.clearTimeout(introTransitionTimer.current);
    try { window.sessionStorage.removeItem(INTRO_SESSION_KEY); } catch { /* session storage can be blocked */ }
    setIntroTransitioning(false);
    setActivePage("District Explorer");
    setShowIntro(true);
    setReplayKey(value => value + 1);
  };

  const retryIntroBoundary = () => {
    window.clearTimeout(introTransitionTimer.current);
    setIntroTransitioning(false);
    setIntroBoundaryKey(value => value + 1);
    setShowIntro(true);
  };

  const startIntoDashboard = () => {
    if (showIntro) {
      const result = earthSceneRef.current?.startKarnatakaFlight({ fast: true });
      if (!result) finishIntro();
    }
    else earthSceneRef.current?.resetToKarnataka();
  };

  const selected = districts.find(
    d => d.name === selectedName
  ) || districts[0];
  const gpmRequestKey = `${selectedName}|${dateStart}|${dateEnd}`;
  const currentGpmResult = gpmResult?.district === selectedName && gpmResult.start_date === dateStart && gpmResult.end_date === dateEnd ? gpmResult : null;
  const missingGpmDates = currentGpmResult?.missing_observation_dates || currentGpmResult?.observations?.filter(row => row.mean_precipitation_mm_day == null).map(row => row.date) || [];
  const currentSatellite = (kind) => {
    const result = satelliteResults[kind];
    return result?.district === selectedName && result.start_date === dateStart && result.end_date === dateEnd ? result : null;
  };
  const currentRecommendation = apiResult?.district === selectedName &&
    apiResult.period?.start === dateStart && apiResult.period?.end === dateEnd ? apiResult : null;

  const filteredDistricts = useMemo(
    () => districts.filter(d =>
      d.name.toLowerCase().includes(search.toLowerCase())
    ),
    [search]
  );

  useEffect(() => {
    getDistrictBoundaries()
      .then(data => setGeoData(data))
      .catch(error => setGeoError(`${error.message} The searchable 31-district list remains available.`));
  }, []);

  useEffect(() => {
    if (!dateStart || !dateEnd || dateEnd < dateStart) return undefined;
    let current = true;
    getGpmDistrict(selectedName, dateStart, dateEnd)
      .then(data => { if (current) setGpmResult(data); })
      .catch(error => { if (current) setGpmError({ key: gpmRequestKey, message: error.message }); })
      .finally(() => { if (current) setGpmDataLoading(false); });
    return () => { current = false; };
  }, [selectedName, dateStart, dateEnd, gpmRequestKey]);

  useEffect(() => {
    let current = true;
    setSatelliteProgress({ modis: null, smap: null });
    const load = async (kind) => {
      setSatelliteLoading(prev => ({ ...prev, [kind]: true }));
      setSatelliteErrors(prev => ({ ...prev, [kind]: "" }));
      try {
        const result = await getSatelliteTimeseries(kind, selectedName, dateStart, dateEnd);
        if (current) setSatelliteResults(prev => ({ ...prev, [kind]: result }));
      } catch (error) {
        if (current) setSatelliteErrors(prev => ({ ...prev, [kind]: error.message }));
      } finally {
        if (current) setSatelliteLoading(prev => ({ ...prev, [kind]: false }));
      }
    };
    if (dateStart && dateEnd && dateEnd >= dateStart) {
      load("modis");
      load("smap");
    } else {
      setSatelliteLoading({ modis: false, smap: false });
    }
    return () => { current = false; };
  }, [selectedName, dateStart, dateEnd]);

  useEffect(() => {
    if (!gpmLoading) return undefined;
    let current = true;
    const refresh = () => getGpmProcessStatus(selectedName, dateStart, dateEnd)
      .then(data => { if (current) setGpmProgress(data); })
      .catch(error => { if (current) setGpmError({ key: gpmRequestKey,
        message: `GPM progress API is not responding (${error.message}). Restart the FastAPI backend so it loads the current queued-processing routes.` }); });
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => { current = false; window.clearInterval(timer); };
  }, [gpmLoading, selectedName, dateStart, dateEnd, gpmRequestKey]);

  const requestGpmProcessing = async () => {
    setGpmLoading(true);
    setGpmError(null);
    try {
      const accepted = await processGpmDistrict(selectedName, dateStart, dateEnd);
      if (!accepted.accepted) {
        setGpmResult(accepted);
        setGpmProgress(accepted.processing || null);
        if (accepted.data_status === "unavailable") setGpmError({ key: gpmRequestKey, message: accepted.unavailable_reason || "NASA GPM data is unavailable." });
        return;
      }
      setGpmProgress(accepted.processing || { stage: "queued" });
      for (let attempt = 0; attempt < 1200; attempt += 1) {
        await new Promise(resolve => window.setTimeout(resolve, 1500));
        const progress = await getGpmProcessStatus(selectedName, dateStart, dateEnd);
        setGpmProgress(progress);
        if (["complete", "partial_success", "failed"].includes(progress.stage)) {
          const data = await getGpmDistrict(selectedName, dateStart, dateEnd);
          setGpmResult({ ...data, processing: data.processing || progress });
          if (progress.stage === "failed" || data.data_status === "unavailable") {
            setGpmError({ key: gpmRequestKey, message: progress.error || data.unavailable_reason || "NASA GPM processing failed." });
          }
          return;
        }
      }
      throw new Error("GPM processing is still running after 30 minutes. Check backend logs and retry; completed granules will be reused.");
    } catch (error) {
      setGpmError({ key: gpmRequestKey, message: error.message });
    } finally {
      setGpmLoading(false);
    }
  };

  const requestSatelliteProcessing = async (kind) => {
    setSatelliteProcessing(prev => ({ ...prev, [kind]: true }));
    setSatelliteErrors(prev => ({ ...prev, [kind]: "" }));
    try {
      const accepted = await processSatelliteDistrict(kind, selectedName, dateStart, dateEnd);
      if (accepted.accepted) {
        setSatelliteProgress(prev => ({ ...prev, [kind]: accepted.processing || { stage: "queued", message: "Processing request queued." } }));
        let finished = false;
        for (let attempt = 0; attempt < 1200; attempt += 1) {
          await new Promise(resolve => window.setTimeout(resolve, 1500));
          const status = await getSatelliteProcessStatus(kind, selectedName, dateStart, dateEnd);
          setSatelliteProgress(prev => ({ ...prev, [kind]: status }));
          if (["completed", "completed_with_gaps", "failed"].includes(status.stage)) {
            finished = true;
            break;
          }
        }
        if (!finished) throw new Error(`${kind.toUpperCase()} processing is still running after 30 minutes. Check backend process status and retry; downloaded granules will be reused.`);
      }
      const result = await getSatelliteTimeseries(kind, selectedName, dateStart, dateEnd);
      setSatelliteResults(prev => ({ ...prev, [kind]: result }));
      if (result.data_status === "unavailable") {
        setSatelliteErrors(prev => ({ ...prev, [kind]: result.unavailable_reason || result.data_status_reason || "NASA observations are unavailable." }));
      }
    } catch (error) {
      setSatelliteErrors(prev => ({ ...prev, [kind]: error.message }));
    } finally {
      setSatelliteProcessing(prev => ({ ...prev, [kind]: false }));
    }
  };

  const navigate = (page) => {
    setActivePage(page);
    setSearch("");
    if (showIntro) startIntoDashboard();
  };

  const invalidateRecommendations = () => {
    recommendationRequestId.current += 1;
    setApiLoading(false);
    setApiError("");
    setApiResult(null);
    setSubmitted(false);
  };

  const selectDistrict = (name) => {
    invalidateRecommendations();
    setSelectedName(name);
    setGpmDataLoading(true);
    setFarmer(prev => ({ ...prev, district: name }));
    setSatelliteResults({ modis: null, smap: null });
    setDistrictCardOpen(true);
    if (showIntro) startIntoDashboard();
  };

  const updateFarmer = (field, value) => {
    invalidateRecommendations();
    setFarmer(prev => ({ ...prev, [field]: value }));
    if (field === "district") { setSelectedName(value); setGpmDataLoading(true); }
  };

  const requestDistrictRecommendations = async () => {
    const requestId = ++recommendationRequestId.current;
    setApiLoading(true);
    setApiError("");
    setApiResult(null);
    try {
      if (dateEnd < dateStart) throw new Error("End date must be on or after the start date.");
      if (soilPh !== "" && (Number(soilPh) < 0 || Number(soilPh) > 14)) throw new Error("Soil pH must be between 0 and 14.");
      const payload = await getDistrictRecommendations({
          district: canonicalDistrict(farmer.district),
          start_date: dateStart,
          end_date: dateEnd,
          soil_type: farmer.soil || null,
          soil_ph: soilPh === "" ? null : Number(soilPh),
          current_crop: farmer.crop || null,
          irrigation_available: farmer.irrigation === "Rainfed" ? false : farmer.irrigation === "Not specified" ? null : true,
          season,
          priority: farmer.priority.toLowerCase().includes("water") ? "water_saving" :
            farmer.priority.toLowerCase().includes("soil") ? "soil_health" :
            farmer.priority.toLowerCase().includes("climate") ? "risk" : "balanced"
      });
      if (requestId !== recommendationRequestId.current) return;
      setApiResult(payload);
      setSubmitted(true);
    } catch (error) {
      if (requestId === recommendationRequestId.current) setApiError(error.message);
    } finally {
      if (requestId === recommendationRequestId.current) setApiLoading(false);
    }
  };

  const renderOverview = () => (
    <>
      <div className="mb-6 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard
          title="Districts covered"
          value={districts.length}
          unit="Districts"
          icon={Map}
          color="green"
          description={geoData ? `${geoData.district_count || geoData.features?.length || 0} current polygons validated by the backend` : "31 district names; map boundaries unavailable"}
        />
        <StatCard
          title="GPM rainfall total"
          value={currentGpmResult?.data_status === "available" || currentGpmResult?.data_status === "cached" ? currentGpmResult.period_total_precipitation_mm ?? "Unavailable" : gpmDataLoading ? "Loading…" : "Unavailable"}
          unit="mm"
          icon={Droplets}
          color="blue"
          description={currentGpmResult ? `NASA GPM IMERG Final · ${currentGpmResult.valid_observation_days}/${currentGpmResult.requested_observation_days} valid days` : "NASA GPM IMERG Final · existing processed timeseries only"}
        />
        <StatCard
          title="Average temperature"
          value={apiResult?.district === selectedName ? apiResult.features?.mean_temperature_c ?? "Unavailable" : "Unavailable"}
          unit="°C"
          icon={Thermometer}
          color="orange"
          description={apiResult?.district === selectedName ? "NASA POWER 2 m air temperature for requested period" : "Available after a recommendation request"}
        />
        <StatCard
          title="Vegetation index"
          value={latestObservation(currentSatellite("modis"), "ndvi", true)?.ndvi ?? (satelliteLoading.modis ? "Loading…" : hasLowSpatialCoverage(currentSatellite("modis"), "ndvi") ? "Insufficient coverage" : "Unavailable")}
          unit="NDVI"
          icon={Trees}
          color="purple"
          description={latestObservation(currentSatellite("modis"), "ndvi", true) ? `NASA MODIS MOD13Q1 · ${latestObservation(currentSatellite("modis"), "ndvi", true).date} · 100% spatial coverage` : "NASA MODIS MOD13Q1 · full-coverage composite required"}
        />
        <StatCard
          title="Surface soil moisture"
          value={latestReliableSmapObservation(currentSatellite("smap"))?.soil_moisture_m3_m3 ?? (satelliteLoading.smap ? "Loading…" : "Unavailable")}
          unit="m³/m³"
          icon={Droplets}
          color="purple"
          description={latestReliableSmapObservation(currentSatellite("smap")) ? `NASA SMAP SPL3SMP_E · ${latestReliableSmapObservation(currentSatellite("smap")).date}` : "NASA SMAP · coverage-qualified observations only"}
        />
        <StatCard
          title="Land surface temperature / ET"
          value="Unavailable"
          unit="ECOSTRESS"
          icon={CloudSun}
          color="orange"
          description="No validated ECOSTRESS backend series is configured for this district."
        />
        <StatCard
          title="Elevation"
          value="Unavailable"
          unit="SRTM"
          icon={Map}
          color="blue"
          description="No district SRTM elevation summary is exposed by the current backend."
        />
      </div>

      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <section className="panel xl:col-span-2">
          <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 className="section-title">Explore Karnataka</h2>
              <p className="section-subtitle">
                Select a district to view agricultural indicators
              </p>
            </div>
            <span className="rounded-full bg-green-50 px-3 py-1.5 text-xs font-semibold text-green-700">
              {geoData?.district_count || geoData?.features?.length || "31"} districts
            </span>
            <span className="rounded-full bg-blue-50 px-3 py-1.5 text-xs font-semibold text-blue-700">
              {sourceLabel(geoData?.source)}
            </span>
          </div>

          {geoError && (
            <p className="mb-3 rounded-lg bg-red-50 p-3 text-sm text-red-700">
              {geoError}
            </p>
          )}

          {!geoData && !geoError && (
            <div className="flex h-32 items-center justify-center text-sm text-gray-500">
              Loading Karnataka district boundaries...
            </div>
          )}

          {geoData && (
            <KarnatakaMap
              selected={selectedName}
              onSelect={selectDistrict}
              geoData={geoData}
              expanded
              reducedMotion={reducedMotion}
            />
          )}

          <div className="mt-4 flex flex-wrap gap-2">
            <span className="map-legend">
              <span className="legend-dot bg-green-600" />
              Selected district
            </span>
            <span className="map-legend">
              <span className="legend-dot bg-green-100" />
              Other districts
            </span>
          </div>
        </section>

        <section className="panel">
          <div className="flex items-center gap-2">
            <MapPin className="text-green-700" size={19} />
            <h2 className="section-title">District insights</h2>
          </div>

          <div className="mt-5 rounded-xl bg-green-50 p-4">
            <p className="text-xs font-semibold uppercase tracking-wider text-green-700">
              Selected location
            </p>
            <h2 className="mt-2 text-2xl font-bold text-gray-900">
              {selected.name}
            </h2>
            <p className="mt-1 text-sm text-gray-500">Karnataka · district selection</p>
          </div>

          <div className="mt-5 space-y-4">
            <div className="detail-row">
              <span>Soil type</span>
              <strong>Enter farm soil details</strong>
            </div>
            <div className="detail-row">
              <span>Major crop</span>
              <strong>Unavailable without verified local data</strong>
            </div>
            <div className="detail-row">
              <span>Rainfall</span>
              <strong>{apiResult?.district === selectedName ? apiResult.features?.rainfall_total_mm ?? "Unavailable" : "Unavailable"}</strong>
            </div>
            <div className="detail-row">
              <span>Soil moisture</span>
              <strong>{apiResult?.district === selectedName ? apiResult.features?.smap_soil_moisture ?? "Unavailable" : "Unavailable"}</strong>
            </div>
          </div>

          <button
            className="primary-btn mt-6 w-full"
            onClick={() => navigate("Farmer Profile")}
          >
            Explore farming options <ChevronRight size={17} />
          </button>
        </section>
      </div>

      <div className="mt-5 grid grid-cols-1 gap-4 xl:grid-cols-3">
        <section className="panel">
          <h2 className="section-title">MODIS vegetation signal</h2>
          <p className="section-subtitle">MOD13Q1 · observations in selected window</p>
          {currentSatellite("modis")?.observations?.some(row => row.ndvi != null) ? <Suspense fallback={<p className="mt-5 text-xs text-gray-500">Loading chart…</p>}><SatelliteIndexCharts observations={currentSatellite("modis").observations} field="ndvi" label="MODIS NDVI" color="#4de0b4"/></Suspense> : <p className="mt-5 rounded-lg bg-gray-50 p-4 text-xs text-gray-500">No usable NDVI observations are available for this district and date range.</p>}
        </section>
        <section className="panel">
          <h2 className="section-title">Surface moisture</h2>
          <p className="section-subtitle">SMAP SPL3SMP_E · coverage-qualified values</p>
          {currentSatellite("smap")?.observations?.some(row => row.soil_moisture_m3_m3 != null) ? <Suspense fallback={<p className="mt-5 text-xs text-gray-500">Loading chart…</p>}><SatelliteIndexCharts observations={currentSatellite("smap").observations} field="soil_moisture_m3_m3" label="SMAP moisture" color="#69cce7"/></Suspense> : <p className="mt-5 rounded-lg bg-gray-50 p-4 text-xs text-gray-500">No coverage-qualified SMAP observations are available for this district and date range.</p>}
        </section>
        <section className="panel">
          <h2 className="section-title">Precipitation record</h2>
          <p className="section-subtitle">GPM IMERG Final · daily district mean</p>
          {currentGpmResult?.observations?.length ? <Suspense fallback={<p className="mt-5 text-xs text-gray-500">Loading chart…</p>}><GpmCharts observations={currentGpmResult.observations} showDaily/></Suspense> : <p className="mt-5 rounded-lg bg-gray-50 p-4 text-xs text-gray-500">No GPM observations are available for this district and date range.</p>}
        </section>
      </div>
    </>
  );

  const renderExplorer = () => (
    (() => {
      const districtResult = apiResult?.district === selectedName ? apiResult : null;
      const gpm = currentGpmResult?.data_status === "available" || currentGpmResult?.data_status === "cached" ? currentGpmResult : null;
      const modis = latestObservation(currentSatellite("modis"), "ndvi", true);
      const smap = latestReliableSmapObservation(currentSatellite("smap"));
      const gpmSeries = gpm?.observations?.map(row => row.mean_precipitation_mm_day).filter(Number.isFinite) || [];
      const smapSeries = currentSatellite("smap")?.observations?.map(row => row.soil_moisture_m3_m3).filter(Number.isFinite) || [];
      const modisSeries = currentSatellite("modis")?.observations?.map(row => row.ndvi).filter(Number.isFinite) || [];
      const powerRain = districtResult?.features?.rainfall_total_mm;
      const rainfall = gpm?.period_total_precipitation_mm ?? powerRain;
      const rainfallSource = gpm ? `NASA GPM IMERG Final · ${gpm.start_date} to ${gpm.end_date}` : powerRain != null ? `NASA POWER · ${districtResult.period?.start || dateStart} to ${districtResult.period?.end || dateEnd}` : "NASA GPM / POWER · unavailable for this selection";
      const feeds = [
        ["POWER", districtResult ? "API RESPONSE" : "NOT LOADED"],
        ["MODIS", currentSatellite("modis")?.data_status?.toUpperCase() || (satelliteLoading.modis ? "CHECKING" : "UNAVAILABLE")],
        ["SMAP", currentSatellite("smap")?.data_status?.toUpperCase() || (satelliteLoading.smap ? "CHECKING" : "UNAVAILABLE")],
        ["GPM", gpm?.data_status?.toUpperCase() || (gpmDataLoading ? "CHECKING" : "UNAVAILABLE")],
      ];
      const recommendations = districtResult?.crop_recommendations || [];

      return <section className="explorer-workspace same-scene-explorer">
        <div className="explorer-heading"><div><p className="field-eyebrow"><span>LIVE DISTRICT GRID</span><i/> KARNATAKA / 31 BOUNDARIES</p><h2>Explore the field signal.</h2><p>Choose a district on the satellite view, from search, or from the selector.</p></div><div className="explorer-data-state"><span className={geoData ? "status-live" : ""}/>{geoData ? `${geoData.features?.length || 31} DISTRICT GEOMETRIES` : geoError ? "BOUNDARIES UNAVAILABLE" : "LOADING BOUNDARIES"}</div></div>
        <div className="scene-mission-card">
          {!geoData && <div className="explorer-map-loading">{geoError || "Loading Karnataka district boundaries…"}</div>}
          <div className="explorer-search-box">
            <Search size={16}/><input value={search} onChange={event => setSearch(event.target.value)} onKeyDown={event => { if (event.key === "Enter" && filteredDistricts[0]) { selectDistrict(filteredDistricts[0].name); setSearch(""); } }} placeholder="Find a Karnataka district" aria-label="Search Karnataka districts"/>
            {search && <button aria-label="Clear district search" onClick={() => setSearch("")}>×</button>}
            {search && <div className="explorer-search-results">{filteredDistricts.slice(0, 6).map(item => <button key={item.name} onClick={() => { selectDistrict(item.name); setSearch(""); }}>{item.name}<ChevronRight size={14}/></button>)}{filteredDistricts.length === 0 && <span>No matching district</span>}</div>}
          </div>
          <label className="scene-district-picker"><span>ACTIVE DISTRICT</span><select value={selectedName} onChange={event => selectDistrict(event.target.value)}>{districts.map(item => <option key={item.name} value={item.name}>{item.name}</option>)}</select></label>
          <div className="scene-map-tools"><span className="scene-boundary-status"><i className={geoData ? "status-live" : ""}/>{geoData ? `${geoData.features?.length || 31} BOUNDARIES` : geoError ? "BOUNDARIES OFFLINE" : "BOUNDARIES LOADING"}</span><button onClick={() => earthSceneRef.current?.resetToKarnataka()}><MapPin size={14}/> Reset view</button></div>
        </div>
        {!districtCardOpen && <button className="district-card-reopen" onClick={() => setDistrictCardOpen(true)}><MapPin size={15}/> District details</button>}
          {districtCardOpen && <aside className="district-info-card" aria-label={`${selected.name} district information`}>
            <div className="district-card-top"><div><span className="card-kicker">ACTIVE DISTRICT · KARNATAKA</span><h3>{selected.name}</h3><p><MapPin size={13}/> {selected.name}, Karnataka, India</p></div><button className="district-card-close" title="Collapse district details" aria-label="Collapse district details" onClick={() => setDistrictCardOpen(false)}>×</button></div>
            <div className="district-metric-grid">
              <DistrictMetric label="Temperature" value={districtResult?.features?.mean_temperature_c} unit="°C" source={districtResult ? `NASA POWER · ${districtResult.period?.start || dateStart} — ${districtResult.period?.end || dateEnd}` : "NASA POWER · unavailable"}/>
              <DistrictMetric label="Rainfall" value={rainfall} unit="mm" source={rainfallSource} series={gpmSeries}/>
              <DistrictMetric label="Soil moisture" value={smap?.soil_moisture_m3_m3} unit="m³/m³" source={smap ? `NASA SMAP · ${smap.date} · ${smap.spatial_coverage_percentage ?? "—"}% coverage` : "NASA SMAP · no coverage-qualified observation"} series={smapSeries}/>
              <DistrictMetric label="Vegetation" value={modis?.ndvi} unit="NDVI" source={modis ? `NASA MODIS · ${modis.date} · ${modis.spatial_coverage_percentage ?? "—"}% coverage` : "NASA MODIS · no full-coverage composite"} series={modisSeries}/>
            </div>
            <div className="district-feed-block"><span className="card-kicker">DATA AVAILABILITY</span><div className="district-feed-list">{feeds.map(([name, status]) => <span key={name}><i className={status === "AVAILABLE" || status === "CACHED" || status === "API RESPONSE" ? "feed-dot is-live" : "feed-dot"}/>{name}<b>{status}</b></span>)}<span><i className="feed-dot"/>ECOSTRESS<b>NOT EXPOSED BY API</b></span><span><i className="feed-dot"/>SRTM<b>NOT EXPOSED BY API</b></span><span><i className="feed-dot"/>GAEZ<b>NOT EXPOSED BY API</b></span></div></div>
            <div className="district-crop-block"><span className="card-kicker">CROP SIGNAL</span>{recommendations.length ? <><p className="crop-prototype-label">Prototype recommendations · verify locally</p><div className="district-crop-list">{recommendations.slice(0, 2).map((crop, index) => { const score = crop.score ?? crop.suitability_score; return <span key={crop.crop || crop.name || crop.crop_name || index}><Sprout size={14}/>{crop.crop || crop.name || crop.crop_name || "Recommendation"}<b>{score != null ? `${score} / 100` : "Score unavailable"}</b></span>; })}</div></> : <p className="district-unavailable">No recommendation response for this district and date window.</p>}</div>
            <p className="district-card-note">Unavailable values are not estimated. Dates and sources are shown with each observation.</p>
          </aside>}
        <div className="scene-observation-strip"><span><i/> NASA EARTH OBSERVATION</span><span>WINDOW {dateStart} — {dateEnd}</span><span>{geoData ? "District geometry ready" : "District geometry loading"}</span></div>
      </section>;
    })()
  );

  const renderClimate = () => (
    <>
      <div className="mb-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
        <AlertTriangle size={17} className="mr-2 inline"/>
        NASA POWER and NASA GPM IMERG are distinct precipitation products. They are not combined; differences do not constitute validation.
      </div>

      <section className="panel mb-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="section-title">Climate Intelligence</h2>
            <p className="section-subtitle">Environmental profile for {selected.name}</p>
          </div>
          <select
            className="input-field max-w-56"
            value={selectedName}
            onChange={e => selectDistrict(e.target.value)}
          >
            {districts.map(d => (
              <option key={d.name}>{d.name}</option>
            ))}
          </select>
          <label className="text-xs text-gray-600">Start date<input type="date" className="input-field mt-1 block" value={dateStart} onChange={e => { invalidateRecommendations(); setDateStart(e.target.value); setGpmDataLoading(true); }}/></label>
          <label className="text-xs text-gray-600">End date<input type="date" className="input-field mt-1 block" min={dateStart} value={dateEnd} onChange={e => { invalidateRecommendations(); setDateEnd(e.target.value); setGpmDataLoading(true); }}/></label>
        </div>
      </section>

      {!currentRecommendation && <div className="mb-4 flex flex-col gap-3 rounded-xl border border-blue-100 bg-blue-50 p-4 sm:flex-row sm:items-center sm:justify-between">
        <p className="text-sm text-blue-900">NASA POWER temperature is loaded with the district climate analysis. It has not been requested for this district and date range yet.</p>
        <button type="button" className="primary-btn shrink-0" onClick={requestDistrictRecommendations} disabled={apiLoading || !dateStart || !dateEnd || dateEnd < dateStart}>
          {apiLoading ? "Loading NASA POWER…" : "Fetch climate & recommendations"}
        </button>
      </div>}
      {apiError && <p role="alert" className="mb-4 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">{apiError}</p>}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard title="GPM period total" value={currentGpmResult?.data_status === "available" || currentGpmResult?.data_status === "cached" ? currentGpmResult.period_total_precipitation_mm ?? "Unavailable" : gpmDataLoading ? "Loading…" : "Unavailable"} unit="mm" icon={Droplets} color="blue" description={currentGpmResult ? `NASA GPM IMERG Final · ${dateStart} to ${dateEnd}` : "Existing processed GPM timeseries only"}/>
        <StatCard title="Mean air temperature" value={currentRecommendation?.features?.mean_temperature_c ?? (apiLoading ? "Loading…" : "Unavailable")} unit="°C" icon={Thermometer} color="orange" description="NASA POWER T2M · requested-period district grid-cell mean"/>
        <StatCard title="NDVI" value={latestObservation(currentSatellite("modis"), "ndvi", true)?.ndvi ?? (satelliteLoading.modis ? "Loading…" : hasLowSpatialCoverage(currentSatellite("modis"), "ndvi") ? "Insufficient coverage" : "Unavailable")} unit="" icon={Trees} color="green" description={latestObservation(currentSatellite("modis"), "ndvi", true) ? "MODIS MOD13Q1 V061 · composite " + latestObservation(currentSatellite("modis"), "ndvi", true).date + " · 100% spatial coverage" : "MODIS MOD13Q1 V061 · no full-coverage composite available"}/>
        <StatCard title="Surface soil moisture" value={latestReliableSmapObservation(currentSatellite("smap"))?.soil_moisture_m3_m3 ?? (satelliteLoading.smap ? "Loading…" : hasLowSpatialCoverage(currentSatellite("smap"), "soil_moisture_m3_m3") ? "Insufficient coverage" : "Unavailable")} unit="m³/m³" icon={Map} color="purple" description={latestReliableSmapObservation(currentSatellite("smap")) ? "SMAP SPL3SMP_E V006 · " + latestReliableSmapObservation(currentSatellite("smap")).date + " · " + latestReliableSmapObservation(currentSatellite("smap")).spatial_coverage_percentage + "% spatial coverage · ~top 5 cm" : `SMAP SPL3SMP_E V006 · requires at least ${currentSatellite("smap")?.minimum_spatial_coverage_percentage ?? 80}% coverage · surface layer (~top 5 cm)`}/>
      </div>

      <section className="panel mt-5">
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
          {[{ kind: "modis", title: "Vegetation Index — NASA MODIS", field: "ndvi", unit: "NDVI", tip: "NDVI is a vegetation greenness index from 16-day MODIS composites; it is not a daily measurement." },
            { kind: "smap", title: "Surface Soil Moisture — NASA SMAP", field: "soil_moisture_m3_m3", unit: "m³/m³", tip: "SMAP represents surface soil moisture (approximately the top 5 cm on average; effective depth varies), not root-zone moisture or total agricultural water availability." }].map(({ kind, title, field, unit, tip }) => {
              const result = currentSatellite(kind);
              const rows = result?.observations || [];
              const minimumCoverage = kind === "modis" ? 100 : result?.minimum_spatial_coverage_percentage ?? 80;
              const chartRows = rows.map(row => ({...row,
                [field]: row.spatial_coverage_percentage >= minimumCoverage ? row[field] : null}));
              const validRows = chartRows.filter(row => row[field] != null);
              const lowCoverageRows = rows.filter(row =>
                (row[field] != null || row.partial_sample_mean_m3_m3 != null) &&
                (row.spatial_coverage_percentage ?? 0) < minimumCoverage);
              const isAvailable = result?.data_status === "available" || result?.data_status === "cached";
              const fromDate = Date.parse(dateStart);
              const toDate = Date.parse(dateEnd);
              const outOfRangeComposites = kind === "modis" ? rows.filter(row => {
                const day = Date.parse(row.date);
                return day < fromDate || day > toDate;
              }) : [];
              return <div key={kind} className="rounded-xl border border-gray-100 p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div><h3 className="font-semibold text-gray-900">{title}</h3><p className="mt-1 text-xs text-gray-500" title={tip}>{tip}</p></div>
                  <button type="button" className="primary-btn inline-flex items-center gap-2" onClick={() => requestSatelliteProcessing(kind)} disabled={satelliteProcessing[kind] || !dateStart || !dateEnd || dateEnd < dateStart}>
                    <RefreshCw size={15} className={satelliteProcessing[kind] ? "animate-spin" : ""}/>{satelliteProcessing[kind] ? "Processing…" : result?.partial_success || satelliteProgress[kind]?.stage === "failed" ? "Resume / retry" : "Fetch / refresh"}
                  </button>
                </div>
                {satelliteErrors[kind] && <p role="alert" className="mt-3 rounded-lg bg-amber-50 p-2 text-sm text-amber-900">{satelliteErrors[kind]}</p>}
                {satelliteProgress[kind] && <div role="status" className="mt-3 rounded bg-blue-50 p-2 text-sm text-blue-900">
                  <p className="font-medium">{satelliteProgress[kind].stage.replaceAll("_", " ")} · {(satelliteProgress[kind].phase || "").replaceAll("_", " ")}: {satelliteProgress[kind].message || "Processing NASA granules…"}</p>
                  <p className="mt-1">Granules: {satelliteProgress[kind].granules_discovered ?? 0} discovered · {satelliteProgress[kind].files_downloaded ?? satelliteProgress[kind].granules_downloaded ?? 0} files downloaded · {satelliteProgress[kind].files_verified ?? ((satelliteProgress[kind].granules_cached ?? 0) + (satelliteProgress[kind].granules_downloaded ?? 0))} files verified · {satelliteProgress[kind].granules_processed ?? 0}/{satelliteProgress[kind].granules_required ?? satelliteProgress[kind].granules_discovered ?? 0} processed · {satelliteProgress[kind].granules_failed ?? 0} failed.</p>
                  {result && <p>Valid district observations: {result.valid_observation_count ?? 0}/{result.requested_observation_count ?? 0}; spatial coverage is reported per date below.</p>}
                  <p>Requested dates represented by granules: {satelliteProgress[kind].dates_with_granules ?? 0}/{satelliteProgress[kind].dates_required ?? 0}.</p>
                  {satelliteProgress[kind].retrying_granule && <p className="mt-1">Retrying {satelliteProgress[kind].retrying_granule.granule} (attempt {satelliteProgress[kind].retrying_granule.attempt}; next retry in {satelliteProgress[kind].retrying_granule.retry_in_seconds}s).</p>}
                  {satelliteProgress[kind].failed_granules?.length > 0 && <p className="mt-1">Failed granules: {satelliteProgress[kind].failed_granules.map(item => `${item.granule} — ${item.error}`).join("; ")}</p>}
                </div>}
                {!result && satelliteLoading[kind] && <p role="status" className="mt-3 text-sm text-gray-600">Checking cached NASA observations for {selected.name}…</p>}
                {result && <>
                  <p className={`mt-3 text-xs font-semibold ${isAvailable ? "text-green-800" : "text-amber-800"}`}>{result.data_status === "cached" ? "CACHED NASA OBSERVATIONS" : isAvailable ? "NASA OBSERVATIONS PROCESSED" : "NASA OBSERVATIONS UNAVAILABLE"} · {result.product || (kind === "modis" ? "MOD13Q1" : "SPL3SMP_E")} V{result.version}</p>
                  <p className="mt-1 text-xs text-gray-500">Requested range: {result.start_date} to {result.end_date}. Last processed: {result.processing_timestamp_utc || "not recorded"}. {satelliteProgress[kind]?.stage && `Processing status: ${satelliteProgress[kind].stage.replaceAll("_", " ")}.`}</p>
                  <p className="mt-1 text-xs text-gray-500">Granules discovered: {result.granules_discovered ?? "not reported"} · files downloaded: {result.files_downloaded ?? result.granules_downloaded ?? "not reported"} · files verified: {result.files_verified ?? result.granules_cached ?? "not reported"} · granules processed: {result.granules_processed ?? "not reported"} · failed: {result.granules_failed ?? 0} · valid district observations: {result.valid_observation_count ?? 0}/{result.requested_observation_count ?? 0}.</p>
                  {isAvailable ? <>
                    <p className="mt-2 text-sm text-gray-700">{kind === "modis" && lowCoverageRows.length > 0 ? <>District-wide NDVI: <strong>Insufficient coverage</strong></> : <>District mean: <strong>{result.district_mean ?? "Unavailable"} {unit}</strong></>} · {result.valid_observation_count}/{result.requested_observation_count} valid observations · {result.coverage_percentage}% temporal coverage</p>
                    <p className="mt-1 text-xs text-gray-500">Spatial coverage is per-observation valid pixels / district pixels. Product resolution: {result.spatial_resolution}. Provider: {result.provider}. Processed: {result.processing_timestamp_utc || "not recorded"}.</p>
                    {outOfRangeComposites.length > 0 && <p className="mt-2 rounded bg-blue-50 p-2 text-sm text-blue-900">MOD13Q1 uses 16-day composites. Composite start date(s) {outOfRangeComposites.map(row => row.date).join(", ")} fall outside the selected range, while their composite windows overlap it. Dates shown are the actual product observation dates.</p>}
                    {lowCoverageRows.length > 0 && <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">Insufficient spatial coverage: {lowCoverageRows.map(row => `${row.date} (${row.spatial_coverage_percentage ?? "unknown"}%; minimum ${minimumCoverage}%)`).join(", ")}. These samples are unavailable as district-wide measurements and are omitted from the chart.</p>}
                    {result.partial_success && <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">Incomplete temporal or spatial coverage. {result.missing_observation_dates?.length ? `Missing dates remain unavailable: ${result.missing_observation_dates.join(", ")}.` : "Some district pixels did not have valid product-quality observations."}</p>}
                    {rows.length > 0 && <div className="mt-3 max-h-52 overflow-auto"><div className="overflow-x-auto"><table className="w-full min-w-[34rem] text-left text-xs"><thead><tr className="border-b text-gray-500"><th className="py-2">{kind === "modis" ? "Composite observation date" : "Observation date"}</th><th className="py-2">Measurement ({unit})</th><th className="py-2">Valid pixels</th><th className="py-2">Spatial coverage</th><th className="py-2">Quality status</th></tr></thead><tbody>{rows.slice(-12).reverse().map(row => <tr key={row.date} className="border-b border-gray-100"><td className="py-2">{row.date}</td><td className="py-2">{row.spatial_coverage_percentage < minimumCoverage ? "Insufficient coverage" : row[field] ?? "Unavailable"}</td><td className="py-2">{row.valid_pixel_count ?? 0}{row.district_pixel_count ? `/${row.district_pixel_count}` : ""}</td><td className="py-2">{row.spatial_coverage_percentage == null ? "Unavailable" : `${row.spatial_coverage_percentage}%`}</td><td className="py-2">{row.spatial_coverage_percentage < minimumCoverage ? `Insufficient spatial coverage (<${minimumCoverage}%)` : row[field] == null ? "No observation" : "Quality screened"}</td></tr>)}</tbody></table></div></div>}
                    {validRows.length > 0 && <Suspense fallback={<p className="mt-3 text-xs text-gray-500">Loading observation chart…</p>}><SatelliteIndexCharts observations={chartRows} field={field} label={unit} color={kind === "modis" ? "#15803d" : "#7c3aed"}/></Suspense>}
                    <p className="mt-2 text-xs text-gray-500">Quality filtering: {result.quality_filtering} · Source status: {result.source_status || result.cache_status}.</p>
                  </> : <><p className="mt-2 text-sm text-gray-600">{result.unavailable_reason || result.data_status_reason || "No quality-screened observations are available for this date range."}</p>{result.insufficient_coverage_dates?.length > 0 && <p className="mt-2 text-sm text-amber-900">Insufficient spatial coverage for district values on: {result.insufficient_coverage_dates.join(", ")}.</p>}{result.missing_observation_dates?.length > 0 && <p className="mt-2 text-sm text-amber-900">Missing/unavailable dates: {result.missing_observation_dates.join(", ")}. They are not zero measurements.</p>}{rows.length > 0 && <div className="mt-3 overflow-x-auto"><table className="w-full min-w-[30rem] text-left text-xs"><thead><tr className="border-b text-gray-500"><th className="py-2">Observation date</th><th className="py-2">Measurement ({unit})</th><th className="py-2">Spatial coverage</th><th className="py-2">Status</th></tr></thead><tbody>{rows.map(row => <tr key={row.date} className="border-b border-gray-100"><td className="py-2">{row.date}</td><td className="py-2">{row.coverage_status === "insufficient_spatial_coverage" || row.coverage_status === "no_district_pixels" ? "Insufficient coverage" : row[field] ?? "Unavailable"}</td><td className="py-2">{row.spatial_coverage_percentage == null ? "Unavailable" : `${row.spatial_coverage_percentage}%`}</td><td className="py-2">{row.coverage_status === "insufficient_spatial_coverage" || row.coverage_status === "no_district_pixels" ? `Insufficient spatial coverage (<${minimumCoverage}%)` : row[field] == null ? "Missing observation" : "Quality screened"}</td></tr>)}</tbody></table></div>}</>}
                </>}
              </div>;
            })}
        </div>
        <p className="mt-4 text-xs text-gray-500">MODIS NDVI and SMAP surface soil moisture are displayed as independent NASA observations. They do not change crop scores or imply root-zone water availability.</p>
      </section>

      <section className="panel mt-5 xl:col-span-2">
        <h2 className="section-title">Historical district series</h2>
        <p className="mt-2 text-sm text-gray-600">Daily district rainfall observations appear when an existing NASA GPM IMERG Final timeseries is available. Missing dates remain unavailable and are not treated as zero rainfall.</p>
      </section>

      <section className="panel mt-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="section-title">Satellite Precipitation — NASA GPM</h2>
            <p className="section-subtitle">IMERG Final Run · GPM_3IMERGDF V07 · 0.1° daily · precipitation (mm/day)</p>
          </div>
          <button type="button" className="primary-btn inline-flex items-center gap-2" onClick={requestGpmProcessing} disabled={gpmLoading || !dateStart || !dateEnd || dateEnd < dateStart}>
            <RefreshCw size={16} className={gpmLoading ? "animate-spin" : ""}/>{gpmLoading ? "Retrieving and processing…" : "Fetch / refresh GPM Final data"}
          </button>
        </div>
        {gpmError?.key === gpmRequestKey && <div role="alert" className="mt-4 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"><AlertTriangle size={16} className="mr-2 inline"/>{gpmError.message}</div>}
        {gpmLoading && <div className="mt-4 rounded-lg bg-slate-50 p-3 text-sm text-gray-700">
          <p>NASA GPM processing for {selected.name}: {gpmProgress?.stage || "starting"}. Original daily granules are downloaded in small batches and clipped locally.</p>
          <p className="mt-1">Found {gpmProgress?.granules_discovered ?? 0} · downloaded {gpmProgress?.granules_downloaded ?? 0} · processed {gpmProgress?.granules_processed ?? 0} · failed {gpmProgress?.granules_failed ?? 0}</p>
        </div>}
        {!currentGpmResult && gpmDataLoading && <p role="status" className="mt-4 text-sm text-gray-600">Loading existing GPM IMERG Final timeseries for {selected.name}… This read-only request does not start a processing job.</p>}
        {!currentGpmResult && !gpmDataLoading && !gpmLoading && gpmError?.key !== gpmRequestKey && <p className="mt-4 text-sm text-gray-600">No GPM timeseries has been loaded for this district and date range.</p>}
        {currentGpmResult && <>
          <p className={`mt-4 text-xs font-semibold ${currentGpmResult.data_status === "available" || currentGpmResult.data_status === "cached" ? "text-green-800" : "text-amber-800"}`}>
            {currentGpmResult.data_status === "cached" ? "CACHED NASA GPM FINAL DATA" : currentGpmResult.source_status === "mixed_live_cached" ? "LIVE + CACHED NASA GPM FINAL DATA" : currentGpmResult.data_status === "available" ? "LIVE NASA GPM FINAL DATA" : "NASA GPM DATA UNAVAILABLE"} · {currentGpmResult.start_date} to {currentGpmResult.end_date}
          </p>
          {currentGpmResult.data_status === "available" || currentGpmResult.data_status === "cached" ? <>
            <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
              {[["Period total",currentGpmResult.period_total_precipitation_mm,"mm"],["Mean daily",currentGpmResult.mean_daily_precipitation_mm,"mm/day"],["Maximum daily",currentGpmResult.maximum_daily_precipitation_mm,"mm/day"],["Minimum daily",currentGpmResult.minimum_daily_precipitation_mm,"mm/day"],["Valid days",currentGpmResult.valid_observation_days,`/${currentGpmResult.requested_observation_days}`],["Temporal coverage",currentGpmResult.coverage_percentage,"%"]].map(([label,value,unit]) => <div key={label} className="rounded-xl bg-gray-50 p-3"><p className="text-xs text-gray-500">{label}</p><p className="mt-1 text-lg font-bold">{value ?? "Unavailable"}<span className="ml-1 text-xs font-normal text-gray-500">{value == null ? "" : unit}</span></p></div>)}
            </div>
            <p className="mt-3 text-xs text-gray-500">Product: {currentGpmResult.product || "GPM_3IMERGDF"} V{currentGpmResult.version || "07"} · Final Run · precipitation (mm/day) · {currentGpmResult.spatial_resolution || "0.1 degree"} · Provider: {currentGpmResult.provenance?.provider || "NASA GES DISC / Earthdata"} · Collection: {currentGpmResult.provenance?.collection_id || "C2723754864-GES_DISC"} · Retrieval: {currentGpmResult.provenance?.retrieval_method || "NASA processed district timeseries"} · processed: {currentGpmResult.processed_at_utc || currentGpmResult.cache_created_at || "not recorded"} · DOI: 10.5067/GPM/IMERGDF/DAY/07</p>
            {(currentGpmResult.partial_success || missingGpmDates.length > 0 || currentGpmResult.coverage_percentage < 100) && <div className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900"><p>Partial coverage: {currentGpmResult.valid_observation_days} of {currentGpmResult.requested_observation_days} requested days have valid GPM observations ({currentGpmResult.coverage_percentage}% coverage). Missing observations are unavailable, not zero rainfall.</p>{missingGpmDates.length > 0 && <p className="mt-1">Missing dates: {missingGpmDates.join(", ")}</p>}</div>}
            {currentGpmResult.processing && <p className="mt-2 text-xs text-gray-600">Retrieval: {currentGpmResult.processing.authentication_status || "unknown"} · capability check: {currentGpmResult.processing.capability_status || "unknown"} · granules found/downloaded/processed/failed: {currentGpmResult.processing.granules_discovered ?? 0}/{currentGpmResult.processing.granules_downloaded ?? 0}/{currentGpmResult.processing.granules_processed ?? 0}/{currentGpmResult.processing.granules_failed ?? 0}</p>}
            {currentGpmResult.warnings?.map((warning, index) => <p key={index} className="mt-2 text-xs text-amber-800">{warning}</p>)}
            {currentGpmResult.observations?.some(row => row.mean_precipitation_mm_day != null) && <Suspense fallback={<p className="mt-4 text-sm text-gray-500">Loading charts…</p>}><GpmCharts observations={currentGpmResult.observations}/></Suspense>}
            {apiResult?.district === selectedName && apiResult.period?.start === dateStart && apiResult.period?.end === dateEnd && apiResult.power_precipitation_observations?.length > 0 && <>
              <div className="mt-5 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">NASA POWER period total: {apiResult.features?.rainfall_total_mm ?? "Unavailable"} mm · NASA GPM period total: {currentGpmResult.period_total_precipitation_mm ?? "Unavailable"} mm · Difference (GPM − POWER): {currentGpmResult.period_total_precipitation_mm != null && apiResult.features?.rainfall_total_mm != null ? `${(currentGpmResult.period_total_precipitation_mm-apiResult.features.rainfall_total_mm).toFixed(3)} mm` : "Unavailable"}. These products differ in retrieval methods, spatial resolution and processing; comparison is not validation.</div>
              <Suspense fallback={null}><GpmCharts observations={currentGpmResult.observations} powerObservations={apiResult.power_precipitation_observations} showDaily={false}/></Suspense>
            </>}
          </> : <p className="mt-3 text-sm text-gray-600">{currentGpmResult.unavailable_reason || "No processed GPM observations are available for this district and date range."}</p>}
        </>}
      </section>
    </>
  );

  const renderFarmer = () => (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
      <section className="panel xl:col-span-2">
        <h2 className="section-title">Create your farm profile</h2>
        <p className="section-subtitle mb-6">
          Enter your farming details to explore suitable rotation strategies.
        </p>

        <form
          onSubmit={e => {
            e.preventDefault();
            requestDistrictRecommendations();
          }}
          className="grid grid-cols-1 gap-5 sm:grid-cols-2"
        >
          <label className="form-label">
            District
            <select
              className="input-field mt-2"
              value={farmer.district}
              onChange={e => updateFarmer("district", e.target.value)}
            >
              {districts.map(d => (
                <option key={d.name}>{d.name}</option>
              ))}
            </select>
          </label>

          <label className="form-label">
            Soil type
            <select
              className="input-field mt-2"
              value={farmer.soil}
              onChange={e => updateFarmer("soil", e.target.value)}
            >
              <option value="">Not specified</option>
              {["Red Soil","Black Soil","Laterite","Alluvial Soil","Sandy Soil"].map(s =>
                <option key={s}>{s}</option>
              )}
            </select>
          </label>

          <label className="form-label">
            Current crop
            <select
              className="input-field mt-2"
              value={farmer.crop}
              onChange={e => updateFarmer("crop", e.target.value)}
            >
              <option value="">Not specified</option>
              {["Ragi","Jowar","Rice","Maize","Cotton","Sugarcane","Groundnut","Pulses","Coffee","Coconut"].map(c =>
                <option key={c}>{c}</option>
              )}
            </select>
          </label>

          <label className="form-label">
            Irrigation availability
            <select
              className="input-field mt-2"
              value={farmer.irrigation}
              onChange={e => updateFarmer("irrigation", e.target.value)}
            >
              <option>Not specified</option>
              {["Rainfed","Irrigated (canal/borewell/drip)"].map(i =>
                <option key={i}>{i}</option>
              )}
            </select>
          </label>

          <label className="form-label">
            Soil pH (optional)
            <input
              type="number" min="0" max="14" step="0.1"
              className="input-field mt-2"
              value={soilPh}
              onChange={e => { invalidateRecommendations(); setSoilPh(e.target.value); }}
            />
          </label>

          <label className="form-label">
            Growing season
            <select className="input-field mt-2" value={season} onChange={e => { invalidateRecommendations(); setSeason(e.target.value); }}>
              <option value="kharif">Kharif</option>
              <option value="rabi">Rabi</option>
              <option value="summer">Summer</option>
            </select>
          </label>

          <label className="form-label">
            Climate period — start
            <input type="date" className="input-field mt-2" value={dateStart} onChange={e => { invalidateRecommendations(); setDateStart(e.target.value); setGpmDataLoading(true); }} />
          </label>
          <label className="form-label">
            Climate period — end
            <input type="date" className="input-field mt-2" value={dateEnd} min={dateStart} onChange={e => { invalidateRecommendations(); setDateEnd(e.target.value); setGpmDataLoading(true); }} />
          </label>

          <label className="form-label sm:col-span-2">
            Farming priority
            <select
              className="input-field mt-2"
              value={farmer.priority}
              onChange={e => updateFarmer("priority", e.target.value)}
            >
              {[
                "Improve soil health",
                "Conserve water",
                "Improve productivity",
                "Reduce climate risk"
              ].map(p => <option key={p}>{p}</option>)}
            </select>
          </label>

          <button type="submit" disabled={apiLoading || !dateStart || !dateEnd || dateEnd < dateStart} className="primary-btn sm:col-span-2 disabled:cursor-not-allowed disabled:opacity-60">
            {apiLoading ? "Fetching NASA and crop recommendations..." : "Get live district recommendations"} <ArrowUpRight size={18}/>
          </button>
        </form>

        {apiError && (
          <div className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800">
            <AlertTriangle className="mr-2 inline" size={18}/>{apiError}
          </div>
        )}
        {submitted && apiResult && (
          <div className="mt-5 rounded-xl border border-green-200 bg-green-50 p-4 text-sm text-green-900">
            <CheckCircle2 className="mr-2 inline" size={18}/>
            Backend response received for {apiResult.district}.
            <p className="mt-1 text-xs text-green-800">Climate window: {apiResult.period?.start} to {apiResult.period?.end}. {sourceLabel(apiResult.data_sources?.climate)} · {sourceLabel(apiResult.data_sources?.boundary)}.</p>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="icon-box green mb-4"><Tractor size={22}/></div>
        <h2 className="section-title">Farm profile summary</h2>
        <p className="section-subtitle">Your current input details</p>
        <div className="mt-5 space-y-4">
          {Object.entries(farmer).map(([key, value]) => (
            <div className="detail-row" key={key}>
              <span className="capitalize">{key}</span>
              <strong className="text-right">{value}</strong>
            </div>
          ))}
        </div>
      </section>
    </div>
  );

  const renderApiResults = () => {
    if (!apiResult) return null;
    const climate = apiResult.features || {};
    const crops = apiResult.crop_recommendations || [];
    const rotations = apiResult.rotation_options || [];
    return (
      <section className="panel mt-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="section-title">Backend recommendation results</h2>
            <p className="section-subtitle">{apiResult.district} · {apiResult.period?.start} to {apiResult.period?.end}</p>
          </div>
          <span className="rounded-full bg-green-50 px-3 py-1.5 text-xs font-semibold text-green-800">{sourceLabel(apiResult.data_sources?.climate)} · {sourceLabel(apiResult.data_sources?.boundary)}</span>
        </div>
        <div className="mt-5 grid grid-cols-2 gap-3 md:grid-cols-4">
          {[
            ["Mean temperature", climate.mean_temperature_c, "°C"],
            ["Maximum temperature", climate.mean_max_temperature_c, "°C"],
            ["Minimum temperature", climate.mean_min_temperature_c, "°C"],
            ["Rainfall total", climate.rainfall_total_mm, "mm"],
            ["Relative humidity", climate.mean_relative_humidity_pct, "%"],
            ["Wind speed", climate.mean_wind_speed_m_s, "m/s"],
            ["Solar radiation", climate.mean_solar_radiation_mj_m2_day, "MJ/m²/day"],
            ["POWER grid samples", climate.sample_points, "grid points"]
          ].map(([label, value, unit]) => (
            <div key={label} className="rounded-xl bg-gray-50 p-3">
              <p className="text-xs text-gray-500">{label}</p>
              <p className="mt-1 text-xl font-bold">{value ?? "Unavailable"}<span className="ml-1 text-xs font-normal text-gray-500">{value == null ? "" : unit}</span></p>
            </div>
          ))}
        </div>
        {apiResult.rainfall_evidence && <div className="mt-5 rounded-xl border border-blue-100 bg-blue-50/60 p-4">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <h3 className="font-semibold text-blue-950">NASA GPM rainfall evidence</h3>
              <p className="mt-1 text-xs text-blue-900">{apiResult.rainfall_evidence.source} · {apiResult.rainfall_evidence.product} V{apiResult.rainfall_evidence.version} · {apiResult.rainfall_evidence.district} · {apiResult.rainfall_evidence.observation_period?.start} to {apiResult.rainfall_evidence.observation_period?.end}</p>
            </div>
            <span className={`rounded-full px-3 py-1 text-xs font-semibold ${apiResult.rainfall_evidence.data_status === "available" ? "bg-green-100 text-green-800" : "bg-amber-100 text-amber-900"}`}>{apiResult.rainfall_evidence.data_status === "available" ? "MATCHING PROCESSED DATA" : "NO MATCHING PROCESSED DATA"}</span>
          </div>
          {apiResult.rainfall_evidence.data_status === "available" ? <>
            <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
              {[["Period total",apiResult.rainfall_evidence.period_total_rainfall_mm,"mm"],["Mean daily",apiResult.rainfall_evidence.mean_daily_rainfall_mm_day,"mm/day"],["Valid days",`${apiResult.rainfall_evidence.valid_observation_days}/${apiResult.rainfall_evidence.requested_observation_days}`,""],["Coverage",apiResult.rainfall_evidence.coverage_percentage,"%"]].map(([label,value,unit]) => <div key={label} className="rounded-lg bg-white/80 p-2"><p className="text-xs text-gray-500">{label}</p><p className="mt-1 font-semibold">{value ?? "Unavailable"}{value != null && unit ? ` ${unit}` : ""}</p></div>)}
            </div>
            {apiResult.rainfall_evidence.missing_dates?.length > 0 && <p className="mt-2 text-sm text-amber-900">Missing dates: {apiResult.rainfall_evidence.missing_dates.join(", ")} — unavailable observations, not zero rainfall.</p>}
          </> : <p className="mt-3 text-sm text-gray-700">No processed GPM summary exactly matches this district and recommendation period. Existing recommendation logic continues without GPM evidence.</p>}
          <p className="mt-3 text-sm font-medium text-blue-950">GPM influenced crop or rotation rankings: {apiResult.rainfall_evidence.recommendation_influenced ? "Yes" : "No"}.</p>
          {apiResult.rainfall_evidence.influence_reason && <p className="mt-1 text-xs text-gray-600">{apiResult.rainfall_evidence.influence_reason}</p>}
          {[...(apiResult.rainfall_evidence.warnings || []),...(apiResult.rainfall_evidence.limitations || [])].map((item,index) => <p key={index} className="mt-1 text-xs text-amber-900">{item}</p>)}
          <p className="mt-2 text-xs text-gray-600">Precipitation is not soil moisture or root-zone water availability. Scores and rotation suggestions remain unvalidated prototype decision support.</p>
        </div>}
        <h3 className="mt-6 font-semibold">Recommended crops</h3>
        <p className="mt-1 text-xs text-gray-500">GPM rainfall is reported as evidence only and did not affect these rankings; the crop catalogue’s seasonal water estimates are indicative and not locally validated.</p>
        {crops.length ? (
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {crops.map((crop, index) => (
              <div key={`${crop.crop || crop.name || "crop"}-${index}`} className="rounded-lg border border-gray-100 p-3">
                <span className="font-medium">{index + 1}. {crop.crop || crop.name || crop.crop_name || "Crop"}</span>
                <span className="text-sm font-semibold text-green-700">{crop.score ?? crop.suitability_score ?? "—"} / 100</span>
                <p className="mt-2 text-xs text-gray-500">{(crop.notes || []).join(" ") || `Features: ${(crop.features_used || []).join(", ") || "none reported"}`}</p>
                {crop.recommendation_status === "insufficient_evidence" && <p className="mt-1 text-xs font-semibold text-amber-800">Insufficient evidence to rank this crop.</p>}
                <p className="mt-1 text-xs text-gray-500">Evidence coverage: {crop.evidence_coverage_pct ?? "—"}% · Indicative catalogue water estimate (unvalidated): {crop.water_need_mm_season ?? "—"} mm/season</p>
                {(crop.risks || []).map((risk, i) => <p key={i} className="mt-1 text-xs text-amber-800">Risk: {risk}</p>)}
                <p className="mt-1 text-xs font-semibold text-amber-800">{crop.model_notice || "Prototype decision-support recommendation — requires local agronomist verification."}</p>
              </div>
            ))}
          </div>
        ) : <p className="mt-2 text-sm text-gray-500">No crop recommendations were returned.</p>}
        <h3 className="mt-6 font-semibold">Rotation options</h3>
        {rotations.length ? rotations.map((item, index) => (
          <div key={index} className="mt-2 rounded-lg border border-gray-100 p-3 text-sm">
            <p className="font-semibold">{item.crops?.join(" → ") || item.sequence?.join(" → ") || item.name || `Rotation ${index + 1}`}</p>
            <p className="mt-1 text-gray-500">Score: {item.score ?? item.total_score ?? "Not supplied"}</p>
            {(item.reasons || []).map((reason, i) => <p key={i} className="mt-1 text-xs text-gray-500">{reason}</p>)}
          </div>
        )) : <p className="mt-2 text-sm text-gray-500">No rotation options were returned.</p>}
        {apiResult.limitations?.length > 0 && (
          <div className="mt-5 rounded-lg bg-amber-50 p-3 text-xs leading-5 text-amber-900">
            <strong>Data limitations</strong>
            <ul className="mt-1 list-disc pl-5">{apiResult.limitations.map((item, i) => <li key={i}>{item}</li>)}</ul>
          </div>
        )}
        <h3 className="mt-6 font-semibold">Scenario sensitivity</h3>
        <p className="mt-1 text-xs text-gray-500">{apiResult.scenario_analysis?.method || "No scenario method supplied."}</p>
        <div className="mt-3 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
          {Object.entries(apiResult.scenario_analysis?.scenarios || {}).map(([name, scenario]) => (
            <div className="rounded-lg border border-gray-100 p-3" key={name}>
              <p className="font-semibold capitalize">{name}</p>
              <p className="mt-1 text-xs text-gray-600">Top crop: {scenario.crop_rankings?.[0]?.crop || "Unavailable"}</p>
              {(scenario.assumptions || []).map((item, i) => <p className="mt-1 text-xs text-gray-500" key={i}>{item}</p>)}
            </div>
          ))}
        </div>
        <h3 className="mt-6 font-semibold">Evidence & coverage</h3>
        <p className="mt-1 text-sm text-gray-600">Data coverage {apiResult.evidence_report?.feature_coverage_pct ?? "—"}% ({apiResult.evidence_report?.data_coverage_label || "unavailable"}) · model: {apiResult.evidence_report?.scientific_validation_status || "unvalidated"}. Coverage describes feature availability, not model accuracy.</p>
        <p className="mt-2 text-xs font-semibold text-amber-800">Prototype decision-support recommendation — requires local agronomist verification.</p>
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          {(apiResult.evidence_report?.evidence || []).map((item) => <div key={item.feature} className="rounded-lg bg-gray-50 p-3 text-xs"><strong>{item.feature}</strong>: {item.status}{item.value != null ? ` · ${item.value} ${item.units || ""}` : ""}<p className="text-gray-500">{item.source} · {item.meaning}</p></div>)}
        </div>
      </section>
    );
  };

  const renderPlanner = () => {
    const plans = apiResult?.rotation_options?.length ? apiResult.rotation_options.map((r, i) => ({
      name: r.sequence?.join(" → ") || `Backend rotation ${i + 1}`,
      crops: r.sequence || r.crops || [], score: r.score,
      benefit: (r.reasons || []).join(" ") || "Backend rotation ranking.",
      water: "Water requirement not supplied by the API.",
      risk: "Prototype ranking; review local agronomic guidance.",
    })) : [];
    const plan = plans[Math.min(selectedPlan, Math.max(plans.length - 1, 0))];
    return (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
      <section className="panel xl:col-span-2">
        <h2 className="section-title">Crop Rotation Planner</h2>
        <p className="section-subtitle mb-6">Prototype rotations are shown only when returned by the backend recommendation engine.</p>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {plans.map((item, i) => (
            <button
              key={item.name}
              onClick={() => setSelectedPlan(i)}
              className={`rounded-xl border p-4 text-left transition ${
                selectedPlan === i
                  ? "border-green-600 bg-green-50"
                  : "border-gray-200 hover:border-green-300"
              }`}
            >
              <Sprout className="mb-3 text-green-700" size={23}/>
              <h3 className="font-bold">{item.name}</h3>
              <p className="mt-2 text-xs text-gray-500">
                Score {item.score ?? "not supplied"}
              </p>
            </button>
          ))}
        </div>

        {!plan && <p className="mt-4 rounded-lg bg-gray-50 p-4 text-sm text-gray-600">No rotation sequence is available yet. Submit a farm profile to request one.</p>}
        {plan && <div className="mt-6 rounded-xl bg-green-50 p-5">
          <p className="text-xs font-bold uppercase tracking-wider text-green-700">
            Selected rotation strategy
          </p>
          <h3 className="mt-2 text-xl font-bold text-gray-900">
            {plan.name}
          </h3>

          <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
            {plan.crops.map((crop, i) => (
              <div key={crop} className="rounded-xl bg-white p-4 text-center shadow-sm">
                <span className="text-xs text-gray-400">Season {i+1}</span>
                <Sprout className="mx-auto my-2 text-green-600" size={25}/>
                <p className="font-bold">{crop}</p>
              </div>
            ))}
          </div>

          <div className="mt-5 space-y-3">
            <div>
              <p className="text-sm font-semibold">Potential benefit</p>
              <p className="mt-1 text-sm text-gray-600">
                {plan.benefit}
              </p>
            </div>
            <div>
              <p className="text-sm font-semibold">Water requirement</p>
              <p className="mt-1 text-sm text-gray-600">
                {plan.water}
              </p>
            </div>
            <div>
              <p className="text-sm font-semibold">Considerations</p>
              <p className="mt-1 text-sm text-gray-600">
                {plan.risk}
              </p>
            </div>
          </div>
        </div>}
      </section>

      <section className="panel">
        <div className="icon-box green mb-4"><Leaf size={22}/></div>
        <h2 className="section-title">Farm compatibility</h2>
        <p className="section-subtitle">Current farmer profile</p>
        <div className="mt-5 space-y-4">
          <div className="detail-row">
            <span>District</span><strong>{farmer.district}</strong>
          </div>
          <div className="detail-row">
            <span>Soil</span><strong>{farmer.soil}</strong>
          </div>
          <div className="detail-row">
            <span>Current crop</span><strong>{farmer.crop}</strong>
          </div>
          <div className="detail-row">
            <span>Irrigation</span><strong>{farmer.irrigation}</strong>
          </div>
          <div className="detail-row">
            <span>Priority</span><strong>{farmer.priority}</strong>
          </div>
        </div>
          <p className="mt-5 rounded-lg bg-amber-50 p-3 text-xs leading-5 text-amber-800">
          All returned crop and rotation rankings are prototype outputs and require local agronomist verification.
        </p>
      </section>
    </div>
    );
  };

  const pages = {
    "Overview": renderOverview,
    "District Explorer": renderExplorer,
    "Climate Intelligence": renderClimate,
    "Farmer Profile": renderFarmer,
    "Rotation Planner": renderPlanner
  };

  return (
    <div className="field-app-shell">
      <FieldHeader activePage={activePage} onNavigate={navigate} selectedName={selectedName} onSelectDistrict={selectDistrict} dataStatus={geoData ? "BOUNDARIES READY" : geoError ? "DATA OFFLINE" : "CONNECTING"} imageryStatus={earthImageryStatus} dataOnline={Boolean(geoData)} intro={showIntro} onSkip={startIntoDashboard} onReplay={replayIntro}/>
      <div className={`field-dashboard scene-dashboard ${showIntro && !introTransitioning ? "dashboard-awaiting-flight" : ""} ${introTransitioning ? "dashboard-reveal" : ""}`}>
      <div className="dashboard-ambient" aria-hidden="true"/>
      <main className="field-main">
        <section className="field-page-heading">
          <div>
            <p className="field-eyebrow"><span>MISSION CONTROL</span><i/> KARNATAKA SECTOR 29</p>
            <h1>{activePage === "Overview" ? "Land intelligence, in focus." : activePage}</h1>
            <p className="field-subheading">Satellite observations and farm decision support for <strong>{selected.name}</strong>.</p>
          </div>
          <div className="mission-coordinate-card"><span className="coordinate-icon"><MapPin size={17}/></span><div><small>ACTIVE DISTRICT</small><strong>{selected.name}</strong></div><span className="coordinate-rule"/><span className="coordinate-state">KARNATAKA<br/>INDIA</span></div>
        </section>

        <section className="field-data-ribbon" aria-label="Earth data status">
          <div><span className="ribbon-label">BOUNDARIES</span><strong>{geoData ? `${geoData.district_count || geoData.features?.length || 31} DISTRICTS READY` : geoError ? "UNAVAILABLE" : "LOADING"}</strong></div>
          <div><span className="ribbon-label">NASA GPM IMERG</span><strong>{gpmDataLoading ? "CHECKING" : currentGpmResult?.data_status?.toUpperCase() || "NO SUMMARY"}</strong></div>
          <div><span className="ribbon-label">NASA MODIS + SMAP</span><strong>{satelliteLoading.modis || satelliteLoading.smap ? "CHECKING" : "OBSERVATIONS CHECKED"}</strong></div>
          <div className="ribbon-period"><span className="ribbon-label">ANALYSIS WINDOW</span><strong>{dateStart} — {dateEnd}</strong></div>
        </section>

        <div className="field-page-content">
          {pages[activePage]()}
          {activePage === "Farmer Profile" && renderApiResults()}
        </div>
      </main>

      <footer className="field-footer"><span>FIELD SHIFT / EARTH SYSTEMS</span><span>Backend observations retain source and availability labels. Crop and rotation rankings are prototype decision support.</span><button onClick={replayIntro}>REPLAY ORBITAL APPROACH <ArrowUpRight size={13}/></button></footer>
      </div>
      <EarthIntroBoundary key={introBoundaryKey} onContinue={finishIntro} onRetry={retryIntroBoundary}><Suspense fallback={<div className="earth-intro-loading"><span className="loading-ring"/> Initializing Earth systems…</div>}><EarthIntro ref={earthSceneRef} mode={showIntro ? introTransitioning ? "transition" : "intro" : "dashboard"} replayKey={replayKey} selectedDistrict={selectedName} onDistrictSelect={selectDistrict} onImageryStatus={setEarthImageryStatus} onComplete={finishIntro} reducedMotion={reducedMotion} geoData={geoData}/></Suspense></EarthIntroBoundary>
    </div>
  );
}

export default App;
