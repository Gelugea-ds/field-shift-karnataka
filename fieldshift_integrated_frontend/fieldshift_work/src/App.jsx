import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Map, CloudSun, Sprout, Leaf, Search, Droplets, Thermometer,
  ArrowUpRight, ChevronRight, ChevronUp, ChevronDown, MapPin, Tractor, RefreshCw,
  CheckCircle2, AlertTriangle, RotateCcw, LocateFixed, BarChart3, Layers, SlidersHorizontal,
} from "lucide-react";

import "./App.css";
import "./index.css";

import { districts } from "./data";
import FieldHeader from "./FieldHeader";
import EarthIntroBoundary from "./EarthIntroBoundary";
import { canonicalDistrict, computeFeatureBounds, findDistrictFeature, formatCoord } from "./districtUtils";
import {
  getDistrictRecommendations,
  getDistrictBoundaries,
  getGpmDistrict,
  getGpmProcessStatus,
  processGpmDistrict,
  getSatelliteTimeseries,
  getSatelliteProcessStatus,
  processSatelliteDistrict,
} from "./api";

const GpmCharts = lazy(() => import("./GpmCharts"));
const SatelliteIndexCharts = lazy(() => import("./SatelliteIndexCharts"));
const EarthIntro = lazy(() => import("./EarthIntro"));
const CompactObservationChart = lazy(() =>
  import("./DistrictAnalyticsMini").then(mod => ({ default: mod.CompactObservationChart }))
);

function sourceLabel(source) {
  if (source === "live_nasa") return "LIVE NASA DATA";
  if (source === "cached_nasa") return "CACHED NASA DATA";
  if (source === "mixed_live_cached_nasa") return "LIVE + CACHED NASA DATA";
  if (source === "local_ksrsac_geojson") return "KSRSAC/K-GIS · 31 DISTRICTS";
  if (source === "live_nic_boundary") return "LIVE GIS BOUNDARY";
  if (source === "cached_nic_boundary") return "CACHED GIS BOUNDARY";
  return source || "UNAVAILABLE";
}

function latestObservation(result, field, minimumCoverage = null) {
  return [...(result?.observations || [])].reverse().find(row =>
    row[field] != null &&
    (minimumCoverage == null || row.spatial_coverage_percentage >= (minimumCoverage === true ? 100 : minimumCoverage))
  ) || null;
}

function latestReliableSmapObservation(result) {
  return latestObservation(
    result,
    "soil_moisture_m3_m3",
    result?.minimum_spatial_coverage_percentage ?? 80
  );
}

function hasLowSpatialCoverage(result, field) {
  const minimumCoverage = result?.product === "MOD13Q1" ? 100 : result?.minimum_spatial_coverage_percentage ?? 80;
  return (result?.observations || []).some(row =>
    (row[field] != null || row.partial_sample_mean_m3_m3 != null) &&
    (row.spatial_coverage_percentage ?? 0) < minimumCoverage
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
        <span className="ml-1 text-sm font-medium text-gray-500">{unit}</span>
      </h2>
      <p className="mt-2 text-xs text-gray-400">{description}</p>
    </div>
  );
}

function DistrictMetric({ label, value, unit, source, series = [] }) {
  const available = value !== null && value !== undefined && value !== "";
  const display = !available ? "Unavailable" : typeof value === "number" ? Number(value).toFixed(2) : value;
  const validSeries = series.filter(Number.isFinite);
  const low = validSeries.length ? Math.min(...validSeries) : 0;
  const high = validSeries.length ? Math.max(...validSeries) : 0;
  const points = validSeries.map((item, index) => {
    const x = validSeries.length > 1 ? 2 + (index * 96) / (validSeries.length - 1) : 50;
    const y = high === low ? 12 : 21 - ((item - low) / (high - low)) * 18;
    return `${x},${y}`;
  }).join(" ");

  return (
    <div className={`district-metric ${available ? "has-observation" : ""}`}>
      <span>{label}</span>
      <strong>
        {display}
        {available && unit ? <small> {unit}</small> : null}
      </strong>
      {validSeries.length > 1 && (
        <svg className="district-sparkline" viewBox="0 0 100 24" aria-label={`${label} observation trend`} role="img">
          <polyline points={points} />
        </svg>
      )}
      <p>{source}</p>
    </div>
  );
}

function App() {
  // Always start on the full cinematic Earth intro on fresh load.
  // Users can click Enter Field Shift, scroll down, click Skip intro, or Replay intro anytime.
  const [showIntro, setShowIntro] = useState(true);
  const [introTransitioning, setIntroTransitioning] = useState(false);
  const [introBoundaryKey, setIntroBoundaryKey] = useState(0);
  const [replayKey, setReplayKey] = useState(0);
  const [earthImageryStatus, setEarthImageryStatus] = useState("loading");
  const [imageryMeta, setImageryMeta] = useState({
    tier: "global",
    altitudeMeters: 22500000,
    activeSourceId: "bluemarble",
    activeSourceName: "NASA Blue Marble",
    activeFullName: "NASA GIBS Blue Marble Next Generation",
    activeResolution: "~500 m native (levels 0–8)",
    activeDate: "Static seasonal composite",
    activeLicense: "NASA Earthdata Open Data (Public Domain)",
    activeCredit: "NASA EOSDIS GIBS · Blue Marble Next Generation",
    activeStatus: "loading",
    pendingTiles: 0,
    fallbackNote: "",
    arcgisConfigured: false,
    arcgisStatus: "not_configured",
    regionalStatus: "standby",
    regionalYear: 2025,
    dailyState: "idle",
    dailyDate: "",
    dailyName: "",
    dailyIsArchive: false,
    dailyError: "",
    sceneState: "idle",
    sceneMeta: null,
    sceneError: "",
    baseSource: "NASA GIBS Blue Marble Next Generation",
    activeLayer: "auto",
    modisDate: "",
    modisState: "idle",
  });
  const [overlayLayer, setOverlayLayer] = useState("auto");
  const [agriOverlay, setAgriOverlay] = useState("none");

  const earthSceneRef = useRef(null);
  const headerRef = useRef(null);
  const introTransitionTimer = useRef(null);

  const [reducedMotion, setReducedMotion] = useState(
    () => window.matchMedia?.("(prefers-reduced-motion: reduce)").matches ?? false
  );
  const [activePage, setActivePage] = useState("District Explorer");
  const [leftPanelOpen, setLeftPanelOpen] = useState(true);
  const [districtCardOpen, setDistrictCardOpen] = useState(true);
  const [analyticsTrayOpen, setAnalyticsTrayOpen] = useState(false);

  const [selectedName, setSelectedName] = useState("Mysuru");
  const [search, setSearch] = useState("");
  const [geoData, setGeoData] = useState(null);
  const [geoError, setGeoError] = useState("");

  const [farmer, setFarmer] = useState({
    district: "Mysuru",
    soil: "",
    crop: "",
    irrigation: "",
    priority: "Improve soil health",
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

  // Dynamically measure header height so floating panels never overlap underneath wrapped headers.
  useEffect(() => {
    const node = headerRef.current;
    if (!node) return undefined;
    const applyHeight = () => {
      const h = Math.round(node.getBoundingClientRect().height);
      if (h > 0) document.documentElement.style.setProperty("--header-h", `${h}px`);
    };
    applyHeight();
    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver(applyHeight);
      observer.observe(node);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", applyHeight);
    return () => window.removeEventListener("resize", applyHeight);
  }, []);

  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReducedMotion(query.matches);
    query.addEventListener?.("change", update);
    return () => query.removeEventListener?.("change", update);
  }, []);

  const finishIntro = useCallback(() => {
    setIntroTransitioning(true);
    window.clearTimeout(introTransitionTimer.current);
    introTransitionTimer.current = window.setTimeout(() => {
      setShowIntro(false);
      setIntroTransitioning(false);
      introTransitionTimer.current = null;
    }, reducedMotion ? 20 : 650);
  }, [reducedMotion]);

  useEffect(() => () => window.clearTimeout(introTransitionTimer.current), []);

  const replayIntro = () => {
    window.clearTimeout(introTransitionTimer.current);
    setIntroTransitioning(false);
    setAnalyticsTrayOpen(false);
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
    } else {
      earthSceneRef.current?.resetToKarnataka();
    }
  };

  const selected = districts.find(d => d.name === selectedName) || districts[0];
  const selectedBounds = useMemo(() => {
    const feature = findDistrictFeature(geoData, selectedName);
    return computeFeatureBounds(feature);
  }, [geoData, selectedName]);

  const gpmRequestKey = `${selectedName}|${dateStart}|${dateEnd}`;
  const currentGpmResult =
    gpmResult?.district === selectedName && gpmResult.start_date === dateStart && gpmResult.end_date === dateEnd
      ? gpmResult
      : null;
  const missingGpmDates =
    currentGpmResult?.missing_observation_dates ||
    currentGpmResult?.observations?.filter(row => row.mean_precipitation_mm_day == null).map(row => row.date) ||
    [];

  const currentSatellite = kind => {
    const result = satelliteResults[kind];
    return result?.district === selectedName && result.start_date === dateStart && result.end_date === dateEnd
      ? result
      : null;
  };
  const currentRecommendation =
    apiResult?.district === selectedName &&
    apiResult.period?.start === dateStart &&
    apiResult.period?.end === dateEnd
      ? apiResult
      : null;

  const filteredDistricts = useMemo(
    () => districts.filter(d => d.name.toLowerCase().includes(search.toLowerCase())),
    [search]
  );

  // Load 31 validated Karnataka district boundaries from FastAPI backend.
  useEffect(() => {
    let active = true;
    getDistrictBoundaries()
      .then(data => {
        if (active) {
          setGeoData(data);
          setGeoError("");
        }
      })
      .catch(error => {
        if (active) setGeoError(`${error.message} Searchable 31-district list remains available.`);
      });
    return () => { active = false; };
  }, []);

  // Load existing processed GPM timeseries (read-only).
  useEffect(() => {
    if (!dateStart || !dateEnd || dateEnd < dateStart) return undefined;
    let current = true;
    getGpmDistrict(selectedName, dateStart, dateEnd)
      .then(data => { if (current) setGpmResult(data); })
      .catch(error => { if (current) setGpmError({ key: gpmRequestKey, message: error.message }); })
      .finally(() => { if (current) setGpmDataLoading(false); });
    return () => { current = false; };
  }, [selectedName, dateStart, dateEnd, gpmRequestKey]);

  // Load existing processed MODIS + SMAP timeseries (read-only).
  useEffect(() => {
    let current = true;
    setSatelliteProgress({ modis: null, smap: null });
    const load = async kind => {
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

  // Poll GPM processing status while active.
  useEffect(() => {
    if (!gpmLoading) return undefined;
    let current = true;
    const refresh = () =>
      getGpmProcessStatus(selectedName, dateStart, dateEnd)
        .then(data => { if (current) setGpmProgress(data); })
        .catch(error => {
          if (current) {
            setGpmError({
              key: gpmRequestKey,
              message: `GPM progress API is not responding (${error.message}). Restart the FastAPI backend so it loads the current queued-processing routes.`,
            });
          }
        });
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => {
      current = false;
      window.clearInterval(timer);
    };
  }, [gpmLoading, selectedName, dateStart, dateEnd, gpmRequestKey]);

  const requestGpmProcessing = async () => {
    setGpmLoading(true);
    setGpmError(null);
    try {
      const accepted = await processGpmDistrict(selectedName, dateStart, dateEnd);
      if (!accepted.accepted) {
        setGpmResult(accepted);
        setGpmProgress(accepted.processing || null);
        if (accepted.data_status === "unavailable") {
          setGpmError({ key: gpmRequestKey, message: accepted.unavailable_reason || "NASA GPM data is unavailable." });
        }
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

  const requestSatelliteProcessing = async kind => {
    setSatelliteProcessing(prev => ({ ...prev, [kind]: true }));
    setSatelliteErrors(prev => ({ ...prev, [kind]: "" }));
    try {
      const accepted = await processSatelliteDistrict(kind, selectedName, dateStart, dateEnd);
      if (accepted.accepted) {
        setSatelliteProgress(prev => ({
          ...prev,
          [kind]: accepted.processing || { stage: "queued", message: "Processing request queued." },
        }));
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
        if (!finished) {
          throw new Error(`${kind.toUpperCase()} processing is still running after 30 minutes. Check backend process status and retry; downloaded granules will be reused.`);
        }
      }
      const result = await getSatelliteTimeseries(kind, selectedName, dateStart, dateEnd);
      setSatelliteResults(prev => ({ ...prev, [kind]: result }));
      if (result.data_status === "unavailable") {
        setSatelliteErrors(prev => ({
          ...prev,
          [kind]: result.unavailable_reason || result.data_status_reason || "NASA observations are unavailable.",
        }));
      }
    } catch (error) {
      setSatelliteErrors(prev => ({ ...prev, [kind]: error.message }));
    } finally {
      setSatelliteProcessing(prev => ({ ...prev, [kind]: false }));
    }
  };

  const navigate = page => {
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

  const selectDistrict = name => {
    const resolved = canonicalDistrict(name);
    if (resolved === selectedName) {
      setDistrictCardOpen(true);
      if (showIntro) {
        startIntoDashboard();
      } else {
        earthSceneRef.current?.focusDistrict(resolved);
      }
      return;
    }
    invalidateRecommendations();
    setSelectedName(resolved);
    setGpmDataLoading(true);
    setFarmer(prev => ({ ...prev, district: resolved }));
    setSatelliteResults({ modis: null, smap: null });
    setDistrictCardOpen(true);
    if (showIntro) startIntoDashboard();
  };

  const updateFarmer = (field, value) => {
    invalidateRecommendations();
    setFarmer(prev => ({ ...prev, [field]: value }));
    if (field === "district") {
      setSelectedName(value);
      setGpmDataLoading(true);
    }
  };

  const requestDistrictRecommendations = async () => {
    const requestId = ++recommendationRequestId.current;
    setApiLoading(true);
    setApiError("");
    setApiResult(null);
    try {
      if (dateEnd < dateStart) throw new Error("End date must be on or after the start date.");
      if (soilPh !== "" && (Number(soilPh) < 0 || Number(soilPh) > 14)) {
        throw new Error("Soil pH must be between 0 and 14.");
      }
      const payload = await getDistrictRecommendations({
        district: canonicalDistrict(farmer.district),
        start_date: dateStart,
        end_date: dateEnd,
        soil_type: farmer.soil || null,
        soil_ph: soilPh === "" ? null : Number(soilPh),
        current_crop: farmer.crop || null,
        irrigation_available:
          farmer.irrigation === "Rainfed" ? false : farmer.irrigation === "Not specified" ? null : true,
        season,
        priority: farmer.priority.toLowerCase().includes("water")
          ? "water_saving"
          : farmer.priority.toLowerCase().includes("soil")
            ? "soil_health"
            : farmer.priority.toLowerCase().includes("climate")
              ? "risk"
              : "balanced",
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

  const agriOverlayData = useMemo(() => {
    const modisData = satelliteResults.modis?.district === selectedName
      && satelliteResults.modis.start_date === dateStart
      && satelliteResults.modis.end_date === dateEnd
      ? satelliteResults.modis
      : null;
    const smapData = satelliteResults.smap?.district === selectedName
      && satelliteResults.smap.start_date === dateStart
      && satelliteResults.smap.end_date === dateEnd
      ? satelliteResults.smap
      : null;
    const gpmData = gpmResult?.district === selectedName
      && gpmResult.start_date === dateStart
      && gpmResult.end_date === dateEnd
      && (gpmResult.data_status === "available" || gpmResult.data_status === "cached")
      ? gpmResult
      : null;
    const latestModis = latestObservation(modisData, "ndvi", true);
    const latestSmap = latestReliableSmapObservation(smapData);
    return {
      district: selectedName,
      ndvi: latestModis?.ndvi ?? null,
      ndviDate: latestModis?.date || "",
      soilMoisture: latestSmap?.soil_moisture_m3_m3 ?? null,
      smapDate: latestSmap?.date || "",
      precipMm: gpmData?.period_total_precipitation_mm ?? null,
    };
  }, [satelliteResults, gpmResult, selectedName, dateStart, dateEnd]);

  const formatAltitude = meters => {
    if (!Number.isFinite(meters)) return "—";
    if (meters >= 1_000_000) return `${(meters / 1000).toLocaleString(undefined, { maximumFractionDigits: 0 })} km`;
    if (meters >= 1000) return `${Math.round(meters / 1000)} km`;
    return `${Math.round(meters)} m`;
  };

  const isMapHudPage = activePage === "Overview" || activePage === "District Explorer";

  // Same-map floating dashboard HUD shared cleanly by Overview and District Explorer
  // (one persistent Cesium Viewer stays unobstructed in the center!).
  const renderMapHud = () => {
    const districtResult = currentRecommendation;
    const gpm =
      currentGpmResult?.data_status === "available" || currentGpmResult?.data_status === "cached"
        ? currentGpmResult
        : null;
    const modisData = currentSatellite("modis");
    const smapData = currentSatellite("smap");
    const modis = latestObservation(modisData, "ndvi", true);
    const smap = latestReliableSmapObservation(smapData);

    const gpmSeries = gpm?.observations?.map(row => row.mean_precipitation_mm_day).filter(Number.isFinite) || [];
    const smapSeries = smapData?.observations?.map(row => row.soil_moisture_m3_m3).filter(Number.isFinite) || [];
    const modisSeries = modisData?.observations?.map(row => row.ndvi).filter(Number.isFinite) || [];
    const powerRain = districtResult?.features?.rainfall_total_mm;
    const rainfall = gpm?.period_total_precipitation_mm ?? powerRain;
    const rainfallSource = gpm
      ? `NASA GPM IMERG · ${gpm.valid_observation_days}/${gpm.requested_observation_days} days`
      : powerRain != null
        ? `NASA POWER · ${districtResult.period?.start || dateStart} to ${districtResult.period?.end || dateEnd}`
        : "NASA GPM / POWER · unavailable";

    const feeds = [
      ["POWER", districtResult ? "LOADED" : "IDLE"],
      ["GPM", gpm?.data_status?.toUpperCase() || (gpmDataLoading ? "CHECKING" : "NO DATA")],
      ["MODIS", modisData?.data_status?.toUpperCase() || (satelliteLoading.modis ? "CHECKING" : "NO DATA")],
      ["SMAP", smapData?.data_status?.toUpperCase() || (satelliteLoading.smap ? "CHECKING" : "NO DATA")],
    ];
    const recommendations = districtResult?.crop_recommendations || [];

    const modisChartRows = (modisData?.observations || []).map(row => ({
      ...row,
      ndvi: row.spatial_coverage_percentage >= 100 ? row.ndvi : null,
    }));
    const smapMinCov = smapData?.minimum_spatial_coverage_percentage ?? 80;
    const smapChartRows = (smapData?.observations || []).map(row => ({
      ...row,
      soil_moisture_m3_m3: row.spatial_coverage_percentage >= smapMinCov ? row.soil_moisture_m3_m3 : null,
    }));

    return (
      <div className="map-hud">
        {/* Overview adds a floating top-center KPI pill strip over the exact same Cesium map */}
        {activePage === "Overview" && (
          <div className="overview-kpi-strip" aria-label="Karnataka agricultural summary indicators">
            <div className="overview-kpi-pill">
              <span>Districts</span>
              <strong>{geoData?.district_count || geoData?.features?.length || districts.length}</strong>
              <small>Karnataka</small>
            </div>
            <div className="overview-kpi-pill">
              <span>GPM Rainfall</span>
              <strong>{gpm?.period_total_precipitation_mm != null ? `${Number(gpm.period_total_precipitation_mm).toFixed(1)} mm` : gpmDataLoading ? "Loading…" : "Unavailable"}</strong>
              <small>IMERG Final</small>
            </div>
            <div className="overview-kpi-pill">
              <span>Air Temp</span>
              <strong>{districtResult?.features?.mean_temperature_c != null ? `${Number(districtResult.features.mean_temperature_c).toFixed(1)} °C` : "Unavailable"}</strong>
              <small>NASA POWER</small>
            </div>
            <div className="overview-kpi-pill">
              <span>MODIS NDVI</span>
              <strong>{modis?.ndvi != null ? Number(modis.ndvi).toFixed(3) : satelliteLoading.modis ? "Loading…" : "Unavailable"}</strong>
              <small>MOD13Q1</small>
            </div>
            <div className="overview-kpi-pill">
              <span>SMAP Moisture</span>
              <strong>{smap?.soil_moisture_m3_m3 != null ? `${Number(smap.soil_moisture_m3_m3).toFixed(3)}` : satelliteLoading.smap ? "Loading…" : "Unavailable"}</strong>
              <small>m³/m³</small>
            </div>
          </div>
        )}

        {/* LEFT FLOATING PANEL: Search, 31-district selector, map & imagery controls, date range */}
        {!leftPanelOpen ? (
          <button
            type="button"
            className="dock-reopen-left"
            onClick={() => setLeftPanelOpen(true)}
            aria-label="Open district explorer controls"
          >
            <SlidersHorizontal size={14} /> Controls ({districts.length})
          </button>
        ) : (
          <aside className={`dock-left ${analyticsTrayOpen ? "has-analytics-open" : ""}`} aria-label="District search and map controls">
            <div className="dock-panel-head">
              <div>
                <p className="field-eyebrow"><span>{activePage === "Overview" ? "OVERVIEW" : "EXPLORER"}</span><i /> 31 DISTRICTS</p>
                <h2>Karnataka Grid</h2>
              </div>
              <button
                type="button"
                className="dock-collapse-btn"
                onClick={() => setLeftPanelOpen(false)}
                title="Collapse controls"
                aria-label="Collapse controls"
              >
                ×
              </button>
            </div>

            <div className="dock-search">
              <Search size={14} />
              <input
                value={search}
                onChange={event => setSearch(event.target.value)}
                onKeyDown={event => {
                  if (event.key === "Enter" && filteredDistricts[0]) {
                    selectDistrict(filteredDistricts[0].name);
                    setSearch("");
                  }
                }}
                placeholder="Search 31 districts…"
                aria-label="Search Karnataka districts"
              />
              {search && (
                <button type="button" aria-label="Clear district search" onClick={() => setSearch("")}>×</button>
              )}
            </div>

            <div className="dock-controls-grid">
              <button
                type="button"
                className="dock-tool-btn"
                onClick={() => earthSceneRef.current?.resetToKarnataka()}
                title="Reset camera to full Karnataka"
              >
                <RotateCcw size={12} /> Karnataka
              </button>
              <button
                type="button"
                className="dock-tool-btn"
                onClick={() => earthSceneRef.current?.focusDistrict(selectedName)}
                title={`Zoom to ${selectedName}`}
              >
                <LocateFixed size={12} /> Focus
              </button>
            </div>

            <div className="dock-section-label">
              <strong style={{ display: "inline-flex", alignItems: "center", gap: 4, whiteSpace: "nowrap" }}>
                <Layers size={10} /> Basemap
              </strong>
              <span style={{ whiteSpace: "nowrap" }}>
                {imageryMeta.pendingTiles > 0
                  ? `LOADING ${imageryMeta.pendingTiles}`
                  : `${(imageryMeta.tier || "global").toUpperCase()} · ${formatAltitude(imageryMeta.altitudeMeters)}`}
              </span>
            </div>
            <div className="layer-toggle layer-toggle-quad" role="group" aria-label="Satellite imagery basemap mode">
              <button
                type="button"
                className={overlayLayer === "auto" ? "is-active" : ""}
                onClick={() => setOverlayLayer("auto")}
                title="Automatic altitude-based switching: Blue Marble → Sentinel-2 10m → ArcGIS (if configured)"
              >
                Auto
              </button>
              <button
                type="button"
                className={overlayLayer === "sentinel2_scene" ? "is-active" : ""}
                onClick={() => setOverlayLayer("sentinel2_scene")}
                title="Overlay latest low-cloud Sentinel-2 L2A scene (10 m native) from Planetary Computer STAC"
              >
                S2 Scene
              </button>
              <button
                type="button"
                className={overlayLayer === "bluemarble" ? "is-active" : ""}
                onClick={() => setOverlayLayer("bluemarble")}
                title="NASA GIBS Blue Marble Next Generation (~500 m static composite)"
              >
                Blue Marble
              </button>
              <button
                type="button"
                className={overlayLayer === "daily_swath" ? "is-active" : ""}
                onClick={() => setOverlayLayer("daily_swath")}
                title="Daily coarse swath overlay (VIIRS NOAA-20 375 m / MODIS Terra 250 m archive) — NOT a high-res basemap"
              >
                Swath
              </button>
            </div>
            <div className="imagery-meta-card" aria-live="polite">
              <div className="imagery-meta-row">
                <strong>{imageryMeta.activeSourceName}</strong>
                <span className={`imagery-pill status-${imageryMeta.activeStatus || "loading"}`}>
                  {overlayLayer === "sentinel2_scene" && imageryMeta.sceneState === "loading"
                    ? "SEARCHING"
                    : overlayLayer === "daily_swath" && imageryMeta.dailyState === "loading"
                      ? "CHECKING"
                      : (imageryMeta.activeStatus || "loading").toUpperCase()}
                </span>
              </div>
              <p>{imageryMeta.activeDate} · {imageryMeta.activeResolution}</p>
              {imageryMeta.fallbackNote && (
                <p className="imagery-meta-note">{imageryMeta.fallbackNote}</p>
              )}
            </div>

            <div className="dock-section-label">
              <strong style={{ whiteSpace: "nowrap" }}>Agri Overlays</strong>
              <span style={{ whiteSpace: "nowrap" }}>{agriOverlay === "none" ? "OFF" : agriOverlay.replace("_", " ").toUpperCase()}</span>
            </div>
            <div className="layer-toggle layer-toggle-quad" role="group" aria-label="Agricultural data overlay">
              <button
                type="button"
                className={agriOverlay === "none" ? "is-active" : ""}
                onClick={() => setAgriOverlay("none")}
              >
                None
              </button>
              <button
                type="button"
                className={agriOverlay === "modis_ndvi" ? "is-active" : ""}
                onClick={() => setAgriOverlay("modis_ndvi")}
                title="Color district using real loaded MODIS MOD13Q1 NDVI"
              >
                NDVI
              </button>
              <button
                type="button"
                className={agriOverlay === "smap_moisture" ? "is-active" : ""}
                onClick={() => setAgriOverlay("smap_moisture")}
                title="Color district using real loaded SMAP SPL3SMP_E surface soil moisture"
              >
                SMAP
              </button>
              <button
                type="button"
                className={agriOverlay === "gpm_precip" ? "is-active" : ""}
                onClick={() => setAgriOverlay("gpm_precip")}
                title="Color district using real loaded GPM IMERG Final precipitation total"
              >
                GPM
              </button>
            </div>
            {agriOverlay !== "none" && (
              <p className="imagery-overlay-note">
                {agriOverlay === "modis_ndvi"
                  ? agriOverlayData.ndvi != null
                    ? `${selected.name} NDVI ${agriOverlayData.ndvi.toFixed(3)} (${agriOverlayData.ndviDate}) · other districts unloaded`
                    : `No full-coverage MODIS NDVI loaded for ${selected.name}.`
                  : agriOverlay === "smap_moisture"
                    ? agriOverlayData.soilMoisture != null
                      ? `${selected.name} SMAP ${agriOverlayData.soilMoisture.toFixed(3)} m³/m³ (${agriOverlayData.smapDate}) · other districts unloaded`
                      : `No qualified SMAP observation loaded for ${selected.name}.`
                    : agriOverlayData.precipMm != null
                      ? `${selected.name} GPM ${Number(agriOverlayData.precipMm).toFixed(1)} mm (${dateStart} to ${dateEnd})`
                      : `No GPM summary loaded for ${selected.name}.`}
              </p>
            )}

            <div className="dock-section-label">
              <strong>Observation Window</strong>
            </div>
            <div className="dock-date-grid">
              <label>
                Start
                <input
                  type="date"
                  value={dateStart}
                  onChange={e => {
                    invalidateRecommendations();
                    setDateStart(e.target.value);
                    setGpmDataLoading(true);
                  }}
                />
              </label>
              <label>
                End
                <input
                  type="date"
                  min={dateStart}
                  value={dateEnd}
                  onChange={e => {
                    invalidateRecommendations();
                    setDateEnd(e.target.value);
                    setGpmDataLoading(true);
                  }}
                />
              </label>
            </div>

            <div className="dock-section-label">
              <strong>District Directory</strong>
              <span>{filteredDistricts.length} / {districts.length}</span>
            </div>

            <div className="district-directory" role="listbox" aria-label="Karnataka districts">
              {filteredDistricts.map(item => {
                const isActive = item.name === selectedName;
                return (
                  <button
                    type="button"
                    key={item.name}
                    role="option"
                    aria-selected={isActive}
                    className={`district-row-btn ${isActive ? "is-active" : ""}`}
                    onClick={() => selectDistrict(item.name)}
                  >
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 7, minWidth: 0 }}>
                      <span className="district-row-dot" />
                      <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>{item.name}</span>
                    </span>
                    <ChevronRight size={12} style={{ opacity: isActive ? 1 : 0.45, flexShrink: 0 }} />
                  </button>
                );
              })}
              {filteredDistricts.length === 0 && (
                <p className="district-unavailable" style={{ padding: "8px 4px" }}>No matching district found.</p>
              )}
            </div>

            {geoError && <p className="dock-geo-error" role="status">{geoError}</p>}

            <div className="dock-boundary-note">
              <span className={geoData ? "status-live" : "status-idle"} />
              <span>{geoData ? `${geoData.features?.length || 31} BOUNDARIES · CLICK MAP` : geoError ? "BACKEND OFFLINE" : "LOADING BOUNDARIES…"}</span>
            </div>
          </aside>
        )}

        {/* RIGHT FLOATING PANEL: Selected district info card + metrics + compact real-data chart */}
        {!districtCardOpen ? (
          <button
            type="button"
            className="dock-reopen-right"
            onClick={() => setDistrictCardOpen(true)}
            aria-label="Open district details"
          >
            <MapPin size={14} /> {selected.name}
          </button>
        ) : (
          <aside
            className={`dock-right ${analyticsTrayOpen ? "has-analytics-open" : ""}`}
            aria-label={`${selected.name} district information`}
          >
            <div className="district-card-top">
              <div>
                <span className="card-kicker">ACTIVE DISTRICT · KARNATAKA</span>
                <h3>{selected.name}</h3>
                <p>
                  <MapPin size={11} />
                  {selectedBounds
                    ? `${formatCoord(selectedBounds.lat, "N", "S")} · ${formatCoord(selectedBounds.lon, "E", "W")}`
                    : "Karnataka, India"}
                </p>
              </div>
              <button
                type="button"
                className="dock-collapse-btn"
                title="Collapse district card"
                aria-label="Collapse district card"
                onClick={() => setDistrictCardOpen(false)}
              >
                ×
              </button>
            </div>

            <div className="district-metric-grid">
              <DistrictMetric
                label="Temperature"
                value={districtResult?.features?.mean_temperature_c}
                unit="°C"
                source={districtResult ? `NASA POWER · ${districtResult.period?.start || dateStart}` : "NASA POWER · load in Climate/Profile"}
              />
              <DistrictMetric
                label="Rainfall"
                value={rainfall}
                unit="mm"
                source={rainfallSource}
                series={gpmSeries}
              />
              <DistrictMetric
                label="Soil moisture"
                value={smap?.soil_moisture_m3_m3}
                unit="m³/m³"
                source={smap ? `SMAP · ${smap.date} · ${smap.spatial_coverage_percentage ?? "—"}% cov` : "SMAP · no qualified obs"}
                series={smapSeries}
              />
              <DistrictMetric
                label="Vegetation"
                value={modis?.ndvi}
                unit="NDVI"
                source={modis ? `MODIS · ${modis.date} · 100% cov` : hasLowSpatialCoverage(modisData, "ndvi") ? "MODIS · partial cov only" : "MODIS · unavailable"}
                series={modisSeries}
              />
            </div>

            <div className="district-feed-block">
              <span className="card-kicker">DATA AVAILABILITY</span>
              <div className="district-feed-list">
                {feeds.map(([name, status]) => (
                  <span key={name}>
                    <i className={["AVAILABLE", "CACHED", "LOADED"].includes(status) ? "feed-dot is-live" : "feed-dot"} />
                    {name}
                    <b>{status}</b>
                  </span>
                ))}
                <span><i className="feed-dot" />ECOSTRESS<b>UNAVAILABLE</b></span>
                <span><i className="feed-dot" />SRTM<b>UNAVAILABLE</b></span>
              </div>
            </div>

            <div className="district-crop-block">
              <span className="card-kicker">CROP SIGNAL</span>
              {recommendations.length ? (
                <>
                  <p className="crop-prototype-label">Prototype recommendations · verify locally</p>
                  <div className="district-crop-list">
                    {recommendations.slice(0, 3).map((crop, index) => {
                      const score = crop.score ?? crop.suitability_score;
                      return (
                        <span key={crop.crop || crop.name || crop.crop_name || index}>
                          <Sprout size={13} />
                          {crop.crop || crop.name || crop.crop_name || "Recommendation"}
                          <b>{score != null ? `${score} / 100` : "Score —"}</b>
                        </span>
                      );
                    })}
                  </div>
                </>
              ) : (
                <p className="district-unavailable">
                  No crop recommendation loaded for {selected.name} in this window. Submit a farm profile to query the backend engine.
                </p>
              )}
            </div>

            <div className="district-mini-analytics">
              <span className="card-kicker">OBSERVATION TREND</span>
              <Suspense fallback={<p className="mini-chart-empty">Loading chart…</p>}>
                <CompactObservationChart
                  title="GPM Daily Precipitation"
                  subtitle="IMERG Final V07 · mm/day"
                  observations={currentGpmResult?.observations || []}
                  field="mean_precipitation_mm_day"
                  unit="mm/day"
                  color="#62cce5"
                  gradientId="mini-gpm-grad"
                  height={92}
                  loading={gpmDataLoading}
                  emptyText="No cached GPM daily series for this selection. Open Climate Intelligence to inspect or fetch."
                />
              </Suspense>
            </div>

            <div className="district-card-actions">
              <button type="button" className="district-action-btn" onClick={() => navigate("Climate Intelligence")}>
                <CloudSun size={13} /> Climate data
              </button>
              <button type="button" className="district-action-btn secondary" onClick={() => navigate("Farmer Profile")}>
                <Tractor size={13} /> Farm profile
              </button>
            </div>

            <p className="district-card-note">
              Real NASA observations only — missing dates remain gaps, never zero. Crop rankings require local agronomist verification.
            </p>
          </aside>
        )}

        {/* BOTTOM FLOATING DOCK: observation dates, imagery & data sources, expandable analytics tray */}
        <div className="dock-bottom-wrap">
          {analyticsTrayOpen && (
            <div className="analytics-tray" aria-label="Compact satellite observation analytics">
              <Suspense fallback={<p className="mini-chart-empty">Loading analytics charts…</p>}>
                <CompactObservationChart
                  title="Precipitation · GPM IMERG"
                  subtitle={`Daily mean · ${dateStart} to ${dateEnd}`}
                  observations={currentGpmResult?.observations || []}
                  field="mean_precipitation_mm_day"
                  unit="mm/day"
                  color="#62cce5"
                  gradientId="tray-gpm-grad"
                  height={102}
                  loading={gpmDataLoading}
                  emptyText="No GPM observations cached for this district and window."
                />
                <CompactObservationChart
                  title="Vegetation · MODIS NDVI"
                  subtitle="MOD13Q1 · 100% coverage composites"
                  observations={modisChartRows}
                  field="ndvi"
                  unit="NDVI"
                  color="#52e8be"
                  gradientId="tray-modis-grad"
                  domain={[-0.1, 1]}
                  height={102}
                  loading={satelliteLoading.modis}
                  emptyText="No full-coverage MODIS NDVI composites for this district and window."
                />
                <CompactObservationChart
                  title="Soil Moisture · SMAP"
                  subtitle={`SPL3SMP_E · >=${smapMinCov}% spatial coverage`}
                  observations={smapChartRows}
                  field="soil_moisture_m3_m3"
                  unit="m³/m³"
                  color="#b79bf4"
                  gradientId="tray-smap-grad"
                  domain={[0, 0.7]}
                  height={102}
                  loading={satelliteLoading.smap}
                  emptyText="No coverage-qualified SMAP observations for this district and window."
                />
              </Suspense>
            </div>
          )}

          <footer className="dock-bottom" aria-label="Satellite observation dates and data sources">
            <div className="dock-bottom-group">
              <span className="dock-bottom-badge accent">
                <i className="status-live" />
                WINDOW {dateStart} — {dateEnd}
              </span>
              <span className="dock-bottom-sep" />
              <span className="dock-bottom-badge" title={`${imageryMeta.activeFullName} · ${imageryMeta.activeLicense}`}>
                {imageryMeta.activeSourceName.toUpperCase()} · {imageryMeta.activeDate}
              </span>
              <span className="dock-bottom-sep" />
              <span className="dock-bottom-sources">
                {imageryMeta.activeResolution} · {sourceLabel(geoData?.source)} · POWER · GPM · MOD13Q1 · SMAP
              </span>
            </div>

            <button
              type="button"
              className="dock-tray-toggle"
              onClick={() => setAnalyticsTrayOpen(open => !open)}
              aria-expanded={analyticsTrayOpen}
            >
              <BarChart3 size={13} />
              <span>{analyticsTrayOpen ? "Hide charts" : "Analytics"}</span>
              {analyticsTrayOpen ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
            </button>
          </footer>
        </div>
      </div>
    );
  };

  const renderClimate = () => (
    <>
      <div className="mb-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-800">
        <AlertTriangle size={17} className="mr-2 inline" />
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
          <label className="text-xs text-gray-600">
            Start date
            <input type="date" className="input-field mt-1 block" value={dateStart} onChange={e => { invalidateRecommendations(); setDateStart(e.target.value); setGpmDataLoading(true); }} />
          </label>
          <label className="text-xs text-gray-600">
            End date
            <input type="date" className="input-field mt-1 block" min={dateStart} value={dateEnd} onChange={e => { invalidateRecommendations(); setDateEnd(e.target.value); setGpmDataLoading(true); }} />
          </label>
        </div>
      </section>

      {!currentRecommendation && (
        <div className="mb-4 flex flex-col gap-3 rounded-xl border border-blue-100 bg-blue-50 p-4 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-sm text-blue-900">NASA POWER temperature is loaded with the district climate analysis. It has not been requested for this district and date range yet.</p>
          <button type="button" className="primary-btn shrink-0" onClick={requestDistrictRecommendations} disabled={apiLoading || !dateStart || !dateEnd || dateEnd < dateStart}>
            {apiLoading ? "Loading NASA POWER…" : "Fetch climate & recommendations"}
          </button>
        </div>
      )}
      {apiError && <p role="alert" className="mb-4 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">{apiError}</p>}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatCard title="GPM period total" value={currentGpmResult?.data_status === "available" || currentGpmResult?.data_status === "cached" ? currentGpmResult.period_total_precipitation_mm ?? "Unavailable" : gpmDataLoading ? "Loading…" : "Unavailable"} unit="mm" icon={Droplets} color="blue" description={currentGpmResult ? `NASA GPM IMERG Final · ${dateStart} to ${dateEnd}` : "Existing processed GPM timeseries only"} />
        <StatCard title="Mean air temperature" value={currentRecommendation?.features?.mean_temperature_c ?? (apiLoading ? "Loading…" : "Unavailable")} unit="°C" icon={Thermometer} color="orange" description="NASA POWER T2M · requested-period district grid-cell mean" />
        <StatCard title="NDVI" value={latestObservation(currentSatellite("modis"), "ndvi", true)?.ndvi ?? (satelliteLoading.modis ? "Loading…" : hasLowSpatialCoverage(currentSatellite("modis"), "ndvi") ? "Insufficient coverage" : "Unavailable")} unit="" icon={Map} color="green" description={latestObservation(currentSatellite("modis"), "ndvi", true) ? "MODIS MOD13Q1 V061 · composite " + latestObservation(currentSatellite("modis"), "ndvi", true).date + " · 100% spatial coverage" : "MODIS MOD13Q1 V061 · no full-coverage composite available"} />
        <StatCard title="Surface soil moisture" value={latestReliableSmapObservation(currentSatellite("smap"))?.soil_moisture_m3_m3 ?? (satelliteLoading.smap ? "Loading…" : hasLowSpatialCoverage(currentSatellite("smap"), "soil_moisture_m3_m3") ? "Insufficient coverage" : "Unavailable")} unit="m³/m³" icon={Droplets} color="purple" description={latestReliableSmapObservation(currentSatellite("smap")) ? "SMAP SPL3SMP_E V006 · " + latestReliableSmapObservation(currentSatellite("smap")).date + " · " + latestReliableSmapObservation(currentSatellite("smap")).spatial_coverage_percentage + "% spatial coverage · ~top 5 cm" : `SMAP SPL3SMP_E V006 · requires at least ${currentSatellite("smap")?.minimum_spatial_coverage_percentage ?? 80}% coverage · surface layer (~top 5 cm)`} />
      </div>

      <section className="panel mt-5">
        <div className="grid grid-cols-1 gap-5 xl:grid-cols-2">
          {[
            { kind: "modis", title: "Vegetation Index — NASA MODIS", field: "ndvi", unit: "NDVI", tip: "NDVI is a vegetation greenness index from 16-day MODIS composites; it is not a daily measurement." },
            { kind: "smap", title: "Surface Soil Moisture — NASA SMAP", field: "soil_moisture_m3_m3", unit: "m³/m³", tip: "SMAP represents surface soil moisture (approximately the top 5 cm on average; effective depth varies), not root-zone moisture or total agricultural water availability." },
          ].map(({ kind, title, field, unit, tip }) => {
            const result = currentSatellite(kind);
            const rows = result?.observations || [];
            const minimumCoverage = kind === "modis" ? 100 : result?.minimum_spatial_coverage_percentage ?? 80;
            const chartRows = rows.map(row => ({ ...row, [field]: row.spatial_coverage_percentage >= minimumCoverage ? row[field] : null }));
            const validRows = chartRows.filter(row => row[field] != null);
            const lowCoverageRows = rows.filter(row =>
              (row[field] != null || row.partial_sample_mean_m3_m3 != null) && (row.spatial_coverage_percentage ?? 0) < minimumCoverage
            );
            const isAvailable = result?.data_status === "available" || result?.data_status === "cached";
            const fromDate = Date.parse(dateStart);
            const toDate = Date.parse(dateEnd);
            const outOfRangeComposites = kind === "modis" ? rows.filter(row => {
              const day = Date.parse(row.date);
              return day < fromDate || day > toDate;
            }) : [];
            return (
              <div key={kind} className="rounded-xl border border-gray-100 p-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div>
                    <h3 className="font-semibold text-gray-900">{title}</h3>
                    <p className="mt-1 text-xs text-gray-500" title={tip}>{tip}</p>
                  </div>
                  <button type="button" className="primary-btn inline-flex items-center gap-2" onClick={() => requestSatelliteProcessing(kind)} disabled={satelliteProcessing[kind] || !dateStart || !dateEnd || dateEnd < dateStart}>
                    <RefreshCw size={15} className={satelliteProcessing[kind] ? "animate-spin" : ""} />
                    {satelliteProcessing[kind] ? "Processing…" : result?.partial_success || satelliteProgress[kind]?.stage === "failed" ? "Resume / retry" : "Fetch / refresh"}
                  </button>
                </div>
                {satelliteErrors[kind] && <p role="alert" className="mt-3 rounded-lg bg-amber-50 p-2 text-sm text-amber-900">{satelliteErrors[kind]}</p>}
                {satelliteProgress[kind] && (
                  <div role="status" className="mt-3 rounded bg-blue-50 p-2 text-sm text-blue-900">
                    <p className="font-medium">{satelliteProgress[kind].stage.replaceAll("_", " ")} · {(satelliteProgress[kind].phase || "").replaceAll("_", " ")}: {satelliteProgress[kind].message || "Processing NASA granules…"}</p>
                    <p className="mt-1">Granules: {satelliteProgress[kind].granules_discovered ?? 0} discovered · {satelliteProgress[kind].files_downloaded ?? satelliteProgress[kind].granules_downloaded ?? 0} files downloaded · {satelliteProgress[kind].files_verified ?? ((satelliteProgress[kind].granules_cached ?? 0) + (satelliteProgress[kind].granules_downloaded ?? 0))} files verified · {satelliteProgress[kind].granules_processed ?? 0}/{satelliteProgress[kind].granules_required ?? satelliteProgress[kind].granules_discovered ?? 0} processed · {satelliteProgress[kind].granules_failed ?? 0} failed.</p>
                    {result && <p>Valid district observations: {result.valid_observation_count ?? 0}/{result.requested_observation_count ?? 0}; spatial coverage is reported per date below.</p>}
                    <p>Requested dates represented by granules: {satelliteProgress[kind].dates_with_granules ?? 0}/{satelliteProgress[kind].dates_required ?? 0}.</p>
                    {satelliteProgress[kind].retrying_granule && <p className="mt-1">Retrying {satelliteProgress[kind].retrying_granule.granule} (attempt {satelliteProgress[kind].retrying_granule.attempt}; next retry in {satelliteProgress[kind].retrying_granule.retry_in_seconds}s).</p>}
                    {satelliteProgress[kind].failed_granules?.length > 0 && <p className="mt-1">Failed granules: {satelliteProgress[kind].failed_granules.map(item => `${item.granule} — ${item.error}`).join("; ")}</p>}
                  </div>
                )}
                {!result && satelliteLoading[kind] && <p role="status" className="mt-3 text-sm text-gray-600">Checking cached NASA observations for {selected.name}…</p>}
                {result && (
                  <>
                    <p className={`mt-3 text-xs font-semibold ${isAvailable ? "text-green-800" : "text-amber-800"}`}>{result.data_status === "cached" ? "CACHED NASA OBSERVATIONS" : isAvailable ? "NASA OBSERVATIONS PROCESSED" : "NASA OBSERVATIONS UNAVAILABLE"} · {result.product || (kind === "modis" ? "MOD13Q1" : "SPL3SMP_E")} V{result.version}</p>
                    <p className="mt-1 text-xs text-gray-500">Requested range: {result.start_date} to {result.end_date}. Last processed: {result.processing_timestamp_utc || "not recorded"}. {satelliteProgress[kind]?.stage && `Processing status: ${satelliteProgress[kind].stage.replaceAll("_", " ")}.`}</p>
                    <p className="mt-1 text-xs text-gray-500">Granules discovered: {result.granules_discovered ?? "not reported"} · files downloaded: {result.files_downloaded ?? result.granules_downloaded ?? "not reported"} · files verified: {result.files_verified ?? result.granules_cached ?? "not reported"} · granules processed: {result.granules_processed ?? "not reported"} · failed: {result.granules_failed ?? 0} · valid district observations: {result.valid_observation_count ?? 0}/{result.requested_observation_count ?? 0}.</p>
                    {isAvailable ? (
                      <>
                        <p className="mt-2 text-sm text-gray-700">{kind === "modis" && lowCoverageRows.length > 0 ? <>District-wide NDVI: <strong>Insufficient coverage</strong></> : <>District mean: <strong>{result.district_mean ?? "Unavailable"} {unit}</strong></>} · {result.valid_observation_count}/{result.requested_observation_count} valid observations · {result.coverage_percentage}% temporal coverage</p>
                        <p className="mt-1 text-xs text-gray-500">Spatial coverage is per-observation valid pixels / district pixels. Product resolution: {result.spatial_resolution}. Provider: {result.provider}. Processed: {result.processing_timestamp_utc || "not recorded"}.</p>
                        {outOfRangeComposites.length > 0 && <p className="mt-2 rounded bg-blue-50 p-2 text-sm text-blue-900">MOD13Q1 uses 16-day composites. Composite start date(s) {outOfRangeComposites.map(row => row.date).join(", ")} fall outside the selected range, while their composite windows overlap it. Dates shown are the actual product observation dates.</p>}
                        {lowCoverageRows.length > 0 && <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">Insufficient spatial coverage: {lowCoverageRows.map(row => `${row.date} (${row.spatial_coverage_percentage ?? "unknown"}%; minimum ${minimumCoverage}%)`).join(", ")}. These samples are unavailable as district-wide measurements and are omitted from the chart.</p>}
                        {result.partial_success && <p className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">Incomplete temporal or spatial coverage. {result.missing_observation_dates?.length ? `Missing dates remain unavailable: ${result.missing_observation_dates.join(", ")}.` : "Some district pixels did not have valid product-quality observations."}</p>}
                        {rows.length > 0 && (
                          <div className="mt-3 max-h-52 overflow-auto">
                            <div className="overflow-x-auto">
                              <table className="w-full min-w-[34rem] text-left text-xs">
                                <thead>
                                  <tr className="border-b text-gray-500">
                                    <th className="py-2">{kind === "modis" ? "Composite observation date" : "Observation date"}</th>
                                    <th className="py-2">Measurement ({unit})</th>
                                    <th className="py-2">Valid pixels</th>
                                    <th className="py-2">Spatial coverage</th>
                                    <th className="py-2">Quality status</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {rows.slice(-12).reverse().map(row => (
                                    <tr key={row.date} className="border-b border-gray-100">
                                      <td className="py-2">{row.date}</td>
                                      <td className="py-2">{row.spatial_coverage_percentage < minimumCoverage ? "Insufficient coverage" : row[field] ?? "Unavailable"}</td>
                                      <td className="py-2">{row.valid_pixel_count ?? 0}{row.district_pixel_count ? `/${row.district_pixel_count}` : ""}</td>
                                      <td className="py-2">{row.spatial_coverage_percentage == null ? "Unavailable" : `${row.spatial_coverage_percentage}%`}</td>
                                      <td className="py-2">{row.spatial_coverage_percentage < minimumCoverage ? `Insufficient spatial coverage (<${minimumCoverage}%)` : row[field] == null ? "No observation" : "Quality screened"}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          </div>
                        )}
                        {validRows.length > 0 && (
                          <Suspense fallback={<p className="mt-3 text-xs text-gray-500">Loading observation chart…</p>}>
                            <SatelliteIndexCharts observations={chartRows} field={field} label={unit} color={kind === "modis" ? "#4de0b4" : "#69cce7"} />
                          </Suspense>
                        )}
                        <p className="mt-2 text-xs text-gray-500">Quality filtering: {result.quality_filtering} · Source status: {result.source_status || result.cache_status}.</p>
                      </>
                    ) : (
                      <>
                        <p className="mt-2 text-sm text-gray-600">{result.unavailable_reason || result.data_status_reason || "No quality-screened observations are available for this date range."}</p>
                        {result.insufficient_coverage_dates?.length > 0 && <p className="mt-2 text-sm text-amber-900">Insufficient spatial coverage for district values on: {result.insufficient_coverage_dates.join(", ")}.</p>}
                        {result.missing_observation_dates?.length > 0 && <p className="mt-2 text-sm text-amber-900">Missing/unavailable dates: {result.missing_observation_dates.join(", ")}. They are not zero measurements.</p>}
                      </>
                    )}
                  </>
                )}
              </div>
            );
          })}
        </div>
        <p className="mt-4 text-xs text-gray-500">MODIS NDVI and SMAP surface soil moisture are displayed as independent NASA observations. They do not change crop scores or imply root-zone water availability.</p>
      </section>

      <section className="panel mt-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="section-title">Satellite Precipitation — NASA GPM</h2>
            <p className="section-subtitle">IMERG Final Run · GPM_3IMERGDF V07 · 0.1° daily · precipitation (mm/day)</p>
          </div>
          <button type="button" className="primary-btn inline-flex items-center gap-2" onClick={requestGpmProcessing} disabled={gpmLoading || !dateStart || !dateEnd || dateEnd < dateStart}>
            <RefreshCw size={16} className={gpmLoading ? "animate-spin" : ""} />
            {gpmLoading ? "Retrieving and processing…" : "Fetch / refresh GPM Final data"}
          </button>
        </div>
        {gpmError?.key === gpmRequestKey && <div role="alert" className="mt-4 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"><AlertTriangle size={16} className="mr-2 inline" />{gpmError.message}</div>}
        {gpmLoading && (
          <div className="mt-4 rounded-lg bg-slate-50 p-3 text-sm text-gray-700">
            <p>NASA GPM processing for {selected.name}: {gpmProgress?.stage || "starting"}. Original daily granules are downloaded in small batches and clipped locally.</p>
            <p className="mt-1">Found {gpmProgress?.granules_discovered ?? 0} · downloaded {gpmProgress?.granules_downloaded ?? 0} · processed {gpmProgress?.granules_processed ?? 0} · failed {gpmProgress?.granules_failed ?? 0}</p>
          </div>
        )}
        {!currentGpmResult && gpmDataLoading && <p role="status" className="mt-4 text-sm text-gray-600">Loading existing GPM IMERG Final timeseries for {selected.name}… This read-only request does not start a processing job.</p>}
        {!currentGpmResult && !gpmDataLoading && !gpmLoading && gpmError?.key !== gpmRequestKey && <p className="mt-4 text-sm text-gray-600">No GPM timeseries has been loaded for this district and date range.</p>}
        {currentGpmResult && (
          <>
            <p className={`mt-4 text-xs font-semibold ${currentGpmResult.data_status === "available" || currentGpmResult.data_status === "cached" ? "text-green-800" : "text-amber-800"}`}>
              {currentGpmResult.data_status === "cached" ? "CACHED NASA GPM FINAL DATA" : currentGpmResult.source_status === "mixed_live_cached" ? "LIVE + CACHED NASA GPM FINAL DATA" : currentGpmResult.data_status === "available" ? "LIVE NASA GPM FINAL DATA" : "NASA GPM DATA UNAVAILABLE"} · {currentGpmResult.start_date} to {currentGpmResult.end_date}
            </p>
            {currentGpmResult.data_status === "available" || currentGpmResult.data_status === "cached" ? (
              <>
                <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 xl:grid-cols-6">
                  {[
                    ["Period total", currentGpmResult.period_total_precipitation_mm, "mm"],
                    ["Mean daily", currentGpmResult.mean_daily_precipitation_mm, "mm/day"],
                    ["Maximum daily", currentGpmResult.maximum_daily_precipitation_mm, "mm/day"],
                    ["Minimum daily", currentGpmResult.minimum_daily_precipitation_mm, "mm/day"],
                    ["Valid days", currentGpmResult.valid_observation_days, `/${currentGpmResult.requested_observation_days}`],
                    ["Temporal coverage", currentGpmResult.coverage_percentage, "%"],
                  ].map(([label, value, unit]) => (
                    <div key={label} className="rounded-xl bg-gray-50 p-3">
                      <p className="text-xs text-gray-500">{label}</p>
                      <p className="mt-1 text-lg font-bold">{value ?? "Unavailable"}<span className="ml-1 text-xs font-normal text-gray-500">{value == null ? "" : unit}</span></p>
                    </div>
                  ))}
                </div>
                <p className="mt-3 text-xs text-gray-500">Product: {currentGpmResult.product || "GPM_3IMERGDF"} V{currentGpmResult.version || "07"} · Final Run · precipitation (mm/day) · {currentGpmResult.spatial_resolution || "0.1 degree"} · Provider: {currentGpmResult.provenance?.provider || "NASA GES DISC / Earthdata"} · DOI: 10.5067/GPM/IMERGDF/DAY/07</p>
                {(currentGpmResult.partial_success || missingGpmDates.length > 0 || currentGpmResult.coverage_percentage < 100) && (
                  <div className="mt-2 rounded bg-amber-50 p-2 text-sm text-amber-900">
                    <p>Partial coverage: {currentGpmResult.valid_observation_days} of {currentGpmResult.requested_observation_days} requested days have valid GPM observations ({currentGpmResult.coverage_percentage}% coverage). Missing observations are unavailable, not zero rainfall.</p>
                    {missingGpmDates.length > 0 && <p className="mt-1">Missing dates: {missingGpmDates.join(", ")}</p>}
                  </div>
                )}
                {currentGpmResult.warnings?.map((warning, index) => <p key={index} className="mt-2 text-xs text-amber-800">{warning}</p>)}
                {currentGpmResult.observations?.some(row => row.mean_precipitation_mm_day != null) && (
                  <Suspense fallback={<p className="mt-4 text-sm text-gray-500">Loading charts…</p>}>
                    <GpmCharts observations={currentGpmResult.observations} />
                  </Suspense>
                )}
                {apiResult?.district === selectedName && apiResult.period?.start === dateStart && apiResult.period?.end === dateEnd && apiResult.power_precipitation_observations?.length > 0 && (
                  <>
                    <div className="mt-5 rounded-lg bg-blue-50 p-3 text-sm text-blue-900">NASA POWER period total: {apiResult.features?.rainfall_total_mm ?? "Unavailable"} mm · NASA GPM period total: {currentGpmResult.period_total_precipitation_mm ?? "Unavailable"} mm · Difference (GPM − POWER): {currentGpmResult.period_total_precipitation_mm != null && apiResult.features?.rainfall_total_mm != null ? `${(currentGpmResult.period_total_precipitation_mm - apiResult.features.rainfall_total_mm).toFixed(3)} mm` : "Unavailable"}. These products differ in retrieval methods, spatial resolution and processing; comparison is not validation.</div>
                    <Suspense fallback={null}>
                      <GpmCharts observations={currentGpmResult.observations} powerObservations={apiResult.power_precipitation_observations} showDaily={false} />
                    </Suspense>
                  </>
                )}
              </>
            ) : (
              <p className="mt-3 text-sm text-gray-600">{currentGpmResult.unavailable_reason || "No processed GPM observations are available for this district and date range."}</p>
            )}
          </>
        )}
      </section>
    </>
  );

  const renderFarmer = () => (
    <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
      <section className="panel xl:col-span-2">
        <h2 className="section-title">Create your farm profile</h2>
        <p className="section-subtitle mb-6">Enter your farming details to explore suitable rotation strategies.</p>

        <form onSubmit={e => { e.preventDefault(); requestDistrictRecommendations(); }} className="grid grid-cols-1 gap-5 sm:grid-cols-2">
          <label className="form-label">
            District
            <select className="input-field mt-2" value={farmer.district} onChange={e => updateFarmer("district", e.target.value)}>
              {districts.map(d => <option key={d.name}>{d.name}</option>)}
            </select>
          </label>
          <label className="form-label">
            Soil type
            <select className="input-field mt-2" value={farmer.soil} onChange={e => updateFarmer("soil", e.target.value)}>
              <option value="">Not specified</option>
              {["Red Soil", "Black Soil", "Laterite", "Alluvial Soil", "Sandy Soil"].map(s => <option key={s}>{s}</option>)}
            </select>
          </label>
          <label className="form-label">
            Current crop
            <select className="input-field mt-2" value={farmer.crop} onChange={e => updateFarmer("crop", e.target.value)}>
              <option value="">Not specified</option>
              {["Ragi", "Jowar", "Rice", "Maize", "Cotton", "Sugarcane", "Groundnut", "Pulses", "Coffee", "Coconut"].map(c => <option key={c}>{c}</option>)}
            </select>
          </label>
          <label className="form-label">
            Irrigation availability
            <select className="input-field mt-2" value={farmer.irrigation} onChange={e => updateFarmer("irrigation", e.target.value)}>
              <option>Not specified</option>
              {["Rainfed", "Irrigated (canal/borewell/drip)"].map(i => <option key={i}>{i}</option>)}
            </select>
          </label>
          <label className="form-label">
            Soil pH (optional)
            <input type="number" min="0" max="14" step="0.1" className="input-field mt-2" value={soilPh} onChange={e => { invalidateRecommendations(); setSoilPh(e.target.value); }} />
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
            <select className="input-field mt-2" value={farmer.priority} onChange={e => updateFarmer("priority", e.target.value)}>
              {["Improve soil health", "Conserve water", "Improve productivity", "Reduce climate risk"].map(p => <option key={p}>{p}</option>)}
            </select>
          </label>
          <button type="submit" disabled={apiLoading || !dateStart || !dateEnd || dateEnd < dateStart} className="primary-btn sm:col-span-2 disabled:cursor-not-allowed disabled:opacity-60">
            {apiLoading ? "Fetching NASA and crop recommendations..." : "Get live district recommendations"} <ArrowUpRight size={18} />
          </button>
        </form>

        {apiError && <div className="mt-5 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-800"><AlertTriangle className="mr-2 inline" size={18} />{apiError}</div>}
        {submitted && apiResult && (
          <div className="mt-5 rounded-xl border border-green-200 bg-green-50 p-4 text-sm text-green-900">
            <CheckCircle2 className="mr-2 inline" size={18} />
            Backend response received for {apiResult.district}.
            <p className="mt-1 text-xs text-green-800">Climate window: {apiResult.period?.start} to {apiResult.period?.end}. {sourceLabel(apiResult.data_sources?.climate)} · {sourceLabel(apiResult.data_sources?.boundary)}.</p>
          </div>
        )}
      </section>

      <section className="panel">
        <div className="icon-box green mb-4"><Tractor size={22} /></div>
        <h2 className="section-title">Farm profile summary</h2>
        <p className="section-subtitle">Your current input details</p>
        <div className="mt-5 space-y-4">
          {Object.entries(farmer).map(([key, value]) => (
            <div className="detail-row" key={key}>
              <span className="capitalize">{key}</span>
              <strong className="text-right">{value || "Not specified"}</strong>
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
            ["POWER grid samples", climate.sample_points, "grid points"],
          ].map(([label, value, unit]) => (
            <div key={label} className="rounded-xl bg-gray-50 p-3">
              <p className="text-xs text-gray-500">{label}</p>
              <p className="mt-1 text-xl font-bold">{value ?? "Unavailable"}<span className="ml-1 text-xs font-normal text-gray-500">{value == null ? "" : unit}</span></p>
            </div>
          ))}
        </div>

        {apiResult.rainfall_evidence && (
          <div className="mt-5 rounded-xl border border-blue-100 bg-blue-50/60 p-4">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <h3 className="font-semibold text-blue-950">NASA GPM rainfall evidence</h3>
                <p className="mt-1 text-xs text-blue-900">{apiResult.rainfall_evidence.source} · {apiResult.rainfall_evidence.product} V{apiResult.rainfall_evidence.version} · {apiResult.rainfall_evidence.district} · {apiResult.rainfall_evidence.observation_period?.start} to {apiResult.rainfall_evidence.observation_period?.end}</p>
              </div>
              <span className={`rounded-full px-3 py-1 text-xs font-semibold ${apiResult.rainfall_evidence.data_status === "available" ? "bg-green-100 text-green-800" : "bg-amber-100 text-amber-900"}`}>{apiResult.rainfall_evidence.data_status === "available" ? "MATCHING PROCESSED DATA" : "NO MATCHING PROCESSED DATA"}</span>
            </div>
            {apiResult.rainfall_evidence.data_status === "available" ? (
              <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4">
                {[
                  ["Period total", apiResult.rainfall_evidence.period_total_rainfall_mm, "mm"],
                  ["Mean daily", apiResult.rainfall_evidence.mean_daily_rainfall_mm_day, "mm/day"],
                  ["Valid days", `${apiResult.rainfall_evidence.valid_observation_days}/${apiResult.rainfall_evidence.requested_observation_days}`, ""],
                  ["Coverage", apiResult.rainfall_evidence.coverage_percentage, "%"],
                ].map(([label, value, unit]) => (
                  <div key={label} className="rounded-lg bg-white/80 p-2">
                    <p className="text-xs text-gray-500">{label}</p>
                    <p className="mt-1 font-semibold">{value ?? "Unavailable"}{value != null && unit ? ` ${unit}` : ""}</p>
                  </div>
                ))}
              </div>
            ) : (
              <p className="mt-3 text-sm text-gray-700">No processed GPM summary exactly matches this district and recommendation period. Existing recommendation logic continues without GPM evidence.</p>
            )}
            <p className="mt-3 text-sm font-medium text-blue-950">GPM influenced crop or rotation rankings: {apiResult.rainfall_evidence.recommendation_influenced ? "Yes" : "No"}.</p>
          </div>
        )}

        <h3 className="mt-6 font-semibold">Recommended crops</h3>
        <p className="mt-1 text-xs text-gray-500">GPM rainfall is reported as evidence only and did not affect these rankings; the crop catalogue’s seasonal water estimates are indicative and not locally validated.</p>
        {crops.length ? (
          <div className="mt-3 grid gap-2 sm:grid-cols-2">
            {crops.map((crop, index) => (
              <div key={`${crop.crop || crop.name || "crop"}-${index}`} className="rounded-lg border border-gray-100 p-3">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium">{index + 1}. {crop.crop || crop.name || crop.crop_name || "Crop"}</span>
                  <span className="text-sm font-semibold text-green-700">{crop.score ?? crop.suitability_score ?? "—"} / 100</span>
                </div>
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
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          {(apiResult.evidence_report?.evidence || []).map(item => (
            <div key={item.feature} className="rounded-lg bg-gray-50 p-3 text-xs">
              <strong>{item.feature}</strong>: {item.status}{item.value != null ? ` · ${item.value} ${item.units || ""}` : ""}
              <p className="text-gray-500">{item.source} · {item.meaning}</p>
            </div>
          ))}
        </div>
      </section>
    );
  };

  const renderPlanner = () => {
    const plans = apiResult?.rotation_options?.length
      ? apiResult.rotation_options.map((r, i) => ({
          name: r.sequence?.join(" → ") || `Backend rotation ${i + 1}`,
          crops: r.sequence || r.crops || [],
          score: r.score,
          benefit: (r.reasons || []).join(" ") || "Backend rotation ranking.",
          water: "Water requirement not supplied by the API.",
          risk: "Prototype ranking; review local agronomic guidance.",
        }))
      : [];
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
                  selectedPlan === i ? "border-green-600 bg-green-50" : "border-gray-200 hover:border-green-300"
                }`}
              >
                <Sprout className="mb-3 text-green-700" size={23} />
                <h3 className="font-bold">{item.name}</h3>
                <p className="mt-2 text-xs text-gray-500">Score {item.score ?? "not supplied"}</p>
              </button>
            ))}
          </div>

          {!plan && <p className="mt-4 rounded-lg bg-gray-50 p-4 text-sm text-gray-600">No rotation sequence is available yet. Submit a farm profile to request one.</p>}
          {plan && (
            <div className="mt-6 rounded-xl bg-green-50 p-5">
              <p className="text-xs font-bold uppercase tracking-wider text-green-700">Selected rotation strategy</p>
              <h3 className="mt-2 text-xl font-bold text-gray-900">{plan.name}</h3>
              <div className="mt-5 grid grid-cols-1 gap-3 sm:grid-cols-3">
                {plan.crops.map((crop, i) => (
                  <div key={crop} className="rounded-xl bg-white p-4 text-center shadow-sm">
                    <span className="text-xs text-gray-400">Season {i + 1}</span>
                    <Sprout className="mx-auto my-2 text-green-600" size={25} />
                    <p className="font-bold">{crop}</p>
                  </div>
                ))}
              </div>
              <div className="mt-5 space-y-3">
                <div><p className="text-sm font-semibold">Potential benefit</p><p className="mt-1 text-sm text-gray-600">{plan.benefit}</p></div>
                <div><p className="text-sm font-semibold">Water requirement</p><p className="mt-1 text-sm text-gray-600">{plan.water}</p></div>
                <div><p className="text-sm font-semibold">Considerations</p><p className="mt-1 text-sm text-gray-600">{plan.risk}</p></div>
              </div>
            </div>
          )}
        </section>

        <section className="panel">
          <div className="icon-box green mb-4"><Leaf size={22} /></div>
          <h2 className="section-title">Farm compatibility</h2>
          <p className="section-subtitle">Current farmer profile</p>
          <div className="mt-5 space-y-4">
            <div className="detail-row"><span>District</span><strong>{farmer.district}</strong></div>
            <div className="detail-row"><span>Soil</span><strong>{farmer.soil || "Not specified"}</strong></div>
            <div className="detail-row"><span>Current crop</span><strong>{farmer.crop || "Not specified"}</strong></div>
            <div className="detail-row"><span>Irrigation</span><strong>{farmer.irrigation || "Not specified"}</strong></div>
            <div className="detail-row"><span>Priority</span><strong>{farmer.priority}</strong></div>
          </div>
          <p className="mt-5 rounded-lg bg-amber-50 p-3 text-xs leading-5 text-amber-800">
            All returned crop and rotation rankings are prototype outputs and require local agronomist verification.
          </p>
        </section>
      </div>
    );
  };

  return (
    <div className="field-app-shell">
      {/* SINGLE PERSISTENT CESIUM VIEWER — NEVER DESTROYED ACROSS INTRO / TRANSITION / DASHBOARD / REPLAY */}
      <EarthIntroBoundary
        key={introBoundaryKey}
        onContinue={finishIntro}
        onRetry={retryIntroBoundary}
      >
        <Suspense
          fallback={
            <div className="earth-intro-loading">
              <span className="loading-ring" /> Initializing Earth systems…
            </div>
          }
        >
          <EarthIntro
            ref={earthSceneRef}
            mode={showIntro ? (introTransitioning ? "transition" : "intro") : "dashboard"}
            replayKey={replayKey}
            selectedDistrict={selectedName}
            onDistrictSelect={selectDistrict}
            onImageryStatus={setEarthImageryStatus}
            onImageryMeta={setImageryMeta}
            overlayLayer={overlayLayer}
            agriOverlay={agriOverlay}
            agriOverlayData={agriOverlayData}
            onComplete={finishIntro}
            reducedMotion={reducedMotion}
            geoData={geoData}
          />
        </Suspense>
      </EarthIntroBoundary>

      {/* PERSISTENT FIELD SHIFT HEADER (ALWAYS z-index: 1000 ABOVE MAP AND PANELS) */}
      <FieldHeader
        headerRef={headerRef}
        activePage={activePage}
        onNavigate={navigate}
        selectedName={selectedName}
        onSelectDistrict={selectDistrict}
        dataStatus={geoData ? "BOUNDARIES READY" : geoError ? "API OFFLINE" : "CONNECTING"}
        imageryStatus={earthImageryStatus}
        dataOnline={Boolean(geoData)}
        intro={showIntro}
        onSkip={startIntoDashboard}
        onReplay={replayIntro}
      />

      {/* FLOATING DASHBOARD OVER THE EXACT SAME CESIUM SATELLITE MAP */}
      <div
        className={`scene-dashboard ${
          showIntro && !introTransitioning
            ? "dashboard-awaiting-flight"
            : introTransitioning
              ? "dashboard-reveal"
              : "dashboard-live"
        }`}
      >
        {isMapHudPage ? (
          renderMapHud()
        ) : (
          <div className="overlay-workspace-backdrop field-dashboard">
            <div className="overlay-workspace-inner">
              <section className="field-page-heading">
                <div>
                  <p className="field-eyebrow"><span>MISSION CONTROL</span><i /> KARNATAKA SECTOR 29</p>
                  <h1>{activePage}</h1>
                  <p className="field-subheading">
                    Satellite observations and farm decision support for <strong>{selected.name}</strong>.
                  </p>
                </div>
                <div className="mission-coordinate-card">
                  <span className="coordinate-icon"><MapPin size={17} /></span>
                  <div>
                    <small>ACTIVE DISTRICT</small>
                    <strong>{selected.name}</strong>
                  </div>
                  <span className="coordinate-rule" />
                  <span className="coordinate-state">KARNATAKA<br />INDIA</span>
                </div>
              </section>

              <section className="field-data-ribbon" aria-label="Earth data status">
                <div>
                  <span className="ribbon-label">BOUNDARIES</span>
                  <strong>{geoData ? `${geoData.district_count || geoData.features?.length || 31} DISTRICTS READY` : geoError ? "UNAVAILABLE" : "LOADING"}</strong>
                </div>
                <div>
                  <span className="ribbon-label">NASA GPM IMERG</span>
                  <strong>{gpmDataLoading ? "CHECKING" : currentGpmResult?.data_status?.toUpperCase() || "NO SUMMARY"}</strong>
                </div>
                <div>
                  <span className="ribbon-label">NASA MODIS + SMAP</span>
                  <strong>{satelliteLoading.modis || satelliteLoading.smap ? "CHECKING" : "OBSERVATIONS CHECKED"}</strong>
                </div>
                <div className="ribbon-period">
                  <span className="ribbon-label">ANALYSIS WINDOW</span>
                  <strong>{dateStart} — {dateEnd}</strong>
                </div>
              </section>

              <div className="field-page-content">
                {activePage === "Climate Intelligence" && renderClimate()}
                {activePage === "Farmer Profile" && (
                  <>
                    {renderFarmer()}
                    {renderApiResults()}
                  </>
                )}
                {activePage === "Rotation Planner" && renderPlanner()}
              </div>

              <footer className="field-footer">
                <span>FIELD SHIFT / EARTH SYSTEMS</span>
                <span>Backend observations retain source and availability labels. Crop and rotation rankings are prototype decision support.</span>
                <button type="button" onClick={replayIntro}>
                  REPLAY ORBITAL APPROACH <ArrowUpRight size={13} />
                </button>
              </footer>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

export default App;
