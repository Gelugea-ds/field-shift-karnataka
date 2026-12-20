import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { ArrowDown, LoaderCircle, Radio, RotateCcw } from "lucide-react";
import {
  Cartesian2,
  Cartesian3,
  Color,
  ColorMaterialProperty,
  CustomDataSource,
  EasingFunction,
  EllipsoidTerrainProvider,
  GeoJsonDataSource,
  LabelStyle,
  Math as CesiumMath,
  Matrix4,
  PolylineGlowMaterialProperty,
  Rectangle,
  RequestScheduler,
  ScreenSpaceEventType,
  UrlTemplateImageryProvider,
  VerticalOrigin,
  Viewer,
  WebMercatorTilingScheme,
} from "cesium";
import {
  IMAGERY_PROVIDERS,
  arcgisWorldImageryTileUrl,
  blueMarbleTileUrl,
  enhanceProviderRequests,
  eoxSentinel2TileUrl,
  findLatestSentinel2Scene,
  getImageryTier,
  gibsLayerTileUrl,
  resolveGibsDailyLayer,
} from "./imagery";
import {
  canonicalDistrict,
  computeCollectionCenter,
  computeFeatureBounds,
  extractOuterRings,
  findDistrictFeature,
  findDistrictTarget,
  getEntityDistrictName,
  getFeatureName,
  normalizeDistrict,
  simplifyGeoJsonForDisplay,
} from "./districtUtils";

const rawArcgisToken = import.meta.env.VITE_ARCGIS_API_KEY;
const arcgisToken = typeof rawArcgisToken === "string" ? rawArcgisToken.trim() : "";

const EARTH_HOME = { longitude: 56, latitude: 17, height: 22500000 };
const INDIA_APPROACH = { longitude: 77.5, latitude: 18.8, height: 7800000 };
const KARNATAKA_DEFAULT_BOUNDS = { west: 74.05, south: 11.55, east: 78.6, north: 18.45 };

const smoothCameraEasing = typeof EasingFunction?.CUBIC_IN_OUT === "function"
  ? EasingFunction.CUBIC_IN_OUT
  : value => value * value * (3 - 2 * value);

// Pre-allocated shared materials so hover/selection NEVER forces Cesium to rebuild
// unchanged polygon/polyline batches or allocate objects per frame.
const POLY_MAT_ACTIVE = new ColorMaterialProperty(Color.fromCssColorString("#19e6a0").withAlpha(0.11));
const POLY_MAT_HOVERED = new ColorMaterialProperty(Color.fromCssColorString("#7ff2cf").withAlpha(0.08));
const POLY_MAT_DEFAULT = new ColorMaterialProperty(Color.fromCssColorString("#8dd4c5").withAlpha(0.025));

const LINE_MAT_ACTIVE = new PolylineGlowMaterialProperty({
  glowPower: 0.24,
  taperPower: 1.0,
  color: Color.fromCssColorString("#56ffd0").withAlpha(0.98),
});
const LINE_MAT_HOVERED = new ColorMaterialProperty(Color.fromCssColorString("#dcfff4").withAlpha(0.95));
const LINE_MAT_DEFAULT = new ColorMaterialProperty(Color.fromCssColorString("#b4efe0").withAlpha(0.76));

const DATA_MAT_CACHE = new Map();
function getDataMaterial(cssHex, alpha) {
  const key = `${cssHex}|${alpha}`;
  let mat = DATA_MAT_CACHE.get(key);
  if (!mat) {
    mat = new ColorMaterialProperty(Color.fromCssColorString(cssHex).withAlpha(alpha));
    DATA_MAT_CACHE.set(key, mat);
  }
  return mat;
}

function ndviHex(value) {
  if (!Number.isFinite(value)) return null;
  if (value < 0.2) return "#c9985a";
  if (value < 0.35) return "#c7c465";
  if (value < 0.5) return "#79c470";
  if (value < 0.65) return "#2eae78";
  return "#0f8a68";
}

function moistureHex(value) {
  if (!Number.isFinite(value)) return null;
  if (value < 0.12) return "#c98c5b";
  if (value < 0.22) return "#8ab8c9";
  if (value < 0.34) return "#4b97cf";
  return "#3667b8";
}

function precipHex(value) {
  if (!Number.isFinite(value)) return null;
  if (value < 150) return "#91c9db";
  if (value < 350) return "#4ea8d4";
  if (value < 650) return "#2d78c4";
  if (value < 1000) return "#5053b5";
  return "#7c47b8";
}

function getOverlayFillHex(agriOverlay, agriOverlayData, districtKey) {
  if (!agriOverlay || agriOverlay === "none" || !agriOverlayData) return null;
  const targetKey = normalizeDistrict(canonicalDistrict(agriOverlayData.district || ""));
  if (!targetKey || districtKey !== targetKey) return null;
  if (agriOverlay === "modis_ndvi") return ndviHex(agriOverlayData.ndvi);
  if (agriOverlay === "smap_moisture") return moistureHex(agriOverlayData.soilMoisture);
  if (agriOverlay === "gpm_precip") return precipHex(agriOverlayData.precipMm);
  return null;
}

function createBlueMarbleProvider(callbacks) {
  const provider = new UrlTemplateImageryProvider({
    url: blueMarbleTileUrl(),
    tilingScheme: new WebMercatorTilingScheme(),
    minimumLevel: IMAGERY_PROVIDERS.bluemarble.minLevel,
    maximumLevel: IMAGERY_PROVIDERS.bluemarble.maxLevel,
    hasAlphaChannel: false,
    credit: IMAGERY_PROVIDERS.bluemarble.credit,
  });
  return enhanceProviderRequests(provider, { sourceId: "bluemarble", ...callbacks });
}

function createRegionalSentinelProvider(year, callbacks) {
  const meta = year === 2024 ? IMAGERY_PROVIDERS.s2cloudless2024 : IMAGERY_PROVIDERS.s2cloudless2025;
  const provider = new UrlTemplateImageryProvider({
    url: eoxSentinel2TileUrl(year),
    tilingScheme: new WebMercatorTilingScheme(),
    minimumLevel: meta.minLevel,
    maximumLevel: meta.maxLevel,
    hasAlphaChannel: false,
    credit: meta.credit,
  });
  return enhanceProviderRequests(provider, { sourceId: meta.id, ...callbacks });
}

function createArcgisProvider(token, callbacks) {
  const provider = new UrlTemplateImageryProvider({
    url: arcgisWorldImageryTileUrl(token),
    tilingScheme: new WebMercatorTilingScheme(),
    minimumLevel: IMAGERY_PROVIDERS.arcgis.minLevel,
    maximumLevel: IMAGERY_PROVIDERS.arcgis.maxLevel,
    hasAlphaChannel: false,
    credit: IMAGERY_PROVIDERS.arcgis.credit,
  });
  return enhanceProviderRequests(provider, { sourceId: "arcgis", maxRetries: 1, ...callbacks });
}

function createDailySwathProvider(dailyMeta, callbacks) {
  const provider = new UrlTemplateImageryProvider({
    url: gibsLayerTileUrl(dailyMeta.layerId, dailyMeta.date),
    tilingScheme: new WebMercatorTilingScheme(),
    minimumLevel: 0,
    maximumLevel: 9,
    hasAlphaChannel: false,
    credit: dailyMeta.credit,
  });
  return enhanceProviderRequests(provider, { sourceId: dailyMeta.sourceKey, ...callbacks });
}

function createSentinelSceneProvider(scene, callbacks) {
  const [west, south, east, north] = scene.bbox;
  const provider = new UrlTemplateImageryProvider({
    url: scene.tileUrlTemplate,
    tilingScheme: new WebMercatorTilingScheme(),
    rectangle: Rectangle.fromDegrees(west, south, east, north),
    minimumLevel: IMAGERY_PROVIDERS.sentinel2Scene.minLevel,
    maximumLevel: IMAGERY_PROVIDERS.sentinel2Scene.maxLevel,
    hasAlphaChannel: true,
    credit: scene.credit,
  });
  return enhanceProviderRequests(provider, { sourceId: "sentinel2Scene", maxRetries: 1, ...callbacks });
}

// Dirty-only styling: only touch the 1–2 entities whose visual state actually changed,
// avoiding full 31-district Cesium geometry batch rebuilds on hover or selection.
function applyDistrictStyles(
  polySource,
  borderSource,
  selectedName,
  hoveredName,
  time,
  agriOverlay = "none",
  agriOverlayData = null
) {
  const selectedKey = normalizeDistrict(canonicalDistrict(selectedName));
  const hoveredKey = hoveredName ? normalizeDistrict(canonicalDistrict(hoveredName)) : "";

  if (polySource?.entities?.values) {
    for (const entity of polySource.entities.values) {
      if (!entity.polygon) continue;
      let key = entity._districtKey;
      if (!key) {
        key = normalizeDistrict(canonicalDistrict(getEntityDistrictName(entity, time)));
        entity._districtKey = key;
      }
      const active = key === selectedKey;
      const hovered = !active && hoveredKey && key === hoveredKey;
      const dataHex = getOverlayFillHex(agriOverlay, agriOverlayData, key);
      const nextStyleKey = dataHex
        ? `data:${dataHex}:${active ? "a" : "d"}`
        : active ? "active" : hovered ? "hovered" : "default";

      if (entity._styleKey === nextStyleKey) continue;
      entity._styleKey = nextStyleKey;

      if (dataHex) {
        entity.polygon.material = getDataMaterial(dataHex, active ? 0.42 : 0.34);
      } else {
        entity.polygon.material = active ? POLY_MAT_ACTIVE : hovered ? POLY_MAT_HOVERED : POLY_MAT_DEFAULT;
      }
      if (entity.polygon.outline !== false) {
        entity.polygon.outline = false;
      }
    }
  }

  if (borderSource?.entities?.values) {
    for (const entity of borderSource.entities.values) {
      const key = entity._districtKey;
      if (!key) continue;
      const active = key === selectedKey;
      const hovered = !active && hoveredKey && key === hoveredKey;
      const nextStyleKey = active ? "active" : hovered ? "hovered" : "default";
      if (entity._styleKey === nextStyleKey) continue;
      entity._styleKey = nextStyleKey;

      if (entity.polyline) {
        if (active) {
          entity.polyline.width = 3.8;
          entity.polyline.material = LINE_MAT_ACTIVE;
        } else if (hovered) {
          entity.polyline.width = 2.5;
          entity.polyline.material = LINE_MAT_HOVERED;
        } else {
          entity.polyline.width = 1.45;
          entity.polyline.material = LINE_MAT_DEFAULT;
        }
      }
      if (entity.label) {
        entity.label.show = active || hovered;
      }
    }
  }
}

const EarthIntro = forwardRef(function EarthIntro(
  {
    onComplete,
    mode = "intro",
    selectedDistrict,
    onDistrictSelect,
    onImageryStatus,
    onImageryMeta,
    overlayLayer = "auto",
    agriOverlay = "none",
    agriOverlayData = null,
    replayKey = 0,
    reducedMotion = false,
    geoData,
  },
  ref
) {
  const globeRef = useRef(null);
  const viewerRef = useRef(null);
  const polySourceRef = useRef(null);
  const borderSourceRef = useRef(null);
  const hoverTooltipRef = useRef(null);
  const startFlightRef = useRef(null);
  const resetCameraRef = useRef(null);
  const focusDistrictRef = useRef(null);
  const replayCameraRef = useRef(null);
  const revealBoundariesRef = useRef(null);
  const onCompleteRef = useRef(onComplete);
  const districtSelectRef = useRef(onDistrictSelect);
  const selectedDistrictRef = useRef(selectedDistrict);
  const hoveredDistrictRef = useRef("");
  const previousSelectedRef = useRef(selectedDistrict);
  const modeRef = useRef(mode);
  const overlayLayerRef = useRef(overlayLayer);
  const agriOverlayRef = useRef(agriOverlay);
  const agriOverlayDataRef = useRef(agriOverlayData);
  const reducedMotionRef = useRef(reducedMotion);
  const dataRef = useRef(geoData);
  const lastGeoDataRef = useRef(null);
  const isFlightRunningRef = useRef(false);
  const inKarnatakaRef = useRef(mode === "dashboard");
  const spinEnabledRef = useRef(mode === "intro" && !reducedMotion);

  const regionalLayerRef = useRef(null);
  const arcgisLayerRef = useRef(null);
  const dailyLayerRef = useRef(null);
  const sceneLayerRef = useRef(null);
  const tierRef = useRef("global");
  const pendingCountRef = useRef(0);
  const pendingFlushRef = useRef(null);

  const [phase, setPhase] = useState(mode === "dashboard" ? "KARNATAKA · DISTRICTS IN VIEW" : "ORBITAL SURVEY");
  const [imageryStatus, setImageryStatus] = useState("loading");
  const [imageryMessage, setImageryMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [imageryAttempt, setImageryAttempt] = useState(0);
  const [viewerEpoch, setViewerEpoch] = useState(0);
  const [hoveredDistrict, setHoveredDistrict] = useState("");
  const hoverPosRef = useRef({ x: 0, y: 0 });

  const [tier, setTier] = useState("global");
  const [altitudeMeters, setAltitudeMeters] = useState(EARTH_HOME.height);
  const [pendingTiles, setPendingTiles] = useState(0);
  const [regionalState, setRegionalState] = useState({ status: "standby", year: 2025, error: "" });
  const [arcgisState, setArcgisState] = useState({
    configured: Boolean(arcgisToken),
    status: arcgisToken ? "standby" : "not_configured",
    error: "",
  });
  const [dailyStatus, setDailyStatus] = useState({ state: "idle", meta: null, error: "" });
  const [sceneStatus, setSceneStatus] = useState({ state: "idle", meta: null, error: "" });

  useEffect(() => { dataRef.current = geoData; }, [geoData]);
  useEffect(() => { onCompleteRef.current = onComplete; }, [onComplete]);
  useEffect(() => { districtSelectRef.current = onDistrictSelect; }, [onDistrictSelect]);
  useEffect(() => { selectedDistrictRef.current = selectedDistrict; }, [selectedDistrict]);
  useEffect(() => { reducedMotionRef.current = reducedMotion; }, [reducedMotion]);
  useEffect(() => { modeRef.current = mode; }, [mode]);
  useEffect(() => { overlayLayerRef.current = overlayLayer; }, [overlayLayer]);
  useEffect(() => { agriOverlayRef.current = agriOverlay; }, [agriOverlay]);
  useEffect(() => { agriOverlayDataRef.current = agriOverlayData; }, [agriOverlayData]);
  useEffect(() => { onImageryStatus?.(imageryStatus); }, [imageryStatus, onImageryStatus]);

  // Synchronize visibility of altitude-gated basemap layers whenever tier, mode, or failure flags change.
  const syncLayerVisibility = useRef(null);
  syncLayerVisibility.current = () => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return;
    const forceBlueMarble = overlayLayerRef.current === "bluemarble";
    const isGlobal = tierRef.current === "global";
    const isDistrict = tierRef.current === "district";

    if (regionalLayerRef.current) {
      const shouldShowRegional = !forceBlueMarble && !isGlobal;
      if (regionalLayerRef.current.show !== shouldShowRegional) {
        regionalLayerRef.current.show = shouldShowRegional;
      }
    }

    if (arcgisLayerRef.current) {
      const shouldShowArcgis =
        !forceBlueMarble &&
        isDistrict &&
        arcgisToken &&
        arcgisState.status !== "auth_failed" &&
        arcgisState.status !== "unavailable";
      if (arcgisLayerRef.current.show !== shouldShowArcgis) {
        arcgisLayerRef.current.show = shouldShowArcgis;
      }
    }

    viewer.scene.requestRender();
  };

  useEffect(() => {
    syncLayerVisibility.current?.();
  }, [tier, overlayLayer, arcgisState.status, viewerEpoch]);

  // Compute and emit accurate, non-misleading metadata for the currently displayed imagery stack.
  useEffect(() => {
    let activeMeta = IMAGERY_PROVIDERS.bluemarble;
    let activeDate = IMAGERY_PROVIDERS.bluemarble.observationDate;
    let activeStatus = imageryStatus;
    let fallbackNote = "";

    if (overlayLayer === "daily_swath" && dailyStatus.state === "online" && dailyStatus.meta) {
      activeMeta = dailyStatus.meta.isArchive ? IMAGERY_PROVIDERS.modisDaily : IMAGERY_PROVIDERS.viirsDaily;
      activeDate = `${dailyStatus.meta.date} (${dailyStatus.meta.isArchive ? "archive swath" : "daily swath"})`;
      activeStatus = "online";
      fallbackNote = "Daily swath overlay (250–375 m native), not a continuous high-resolution basemap.";
    } else if (overlayLayer === "sentinel2_scene" && sceneStatus.state === "online" && sceneStatus.meta) {
      activeMeta = IMAGERY_PROVIDERS.sentinel2Scene;
      const cloudText = sceneStatus.meta.cloudCover != null ? ` · ${sceneStatus.meta.cloudCover}% cloud` : "";
      activeDate = `${sceneStatus.meta.date} (${sceneStatus.meta.platform}${cloudText})`;
      activeStatus = "online";
    } else if (overlayLayer !== "bluemarble") {
      if (tier === "district" && arcgisToken && arcgisState.status === "online") {
        activeMeta = IMAGERY_PROVIDERS.arcgis;
        activeDate = IMAGERY_PROVIDERS.arcgis.observationDate;
        activeStatus = "online";
      } else if (tier !== "global" && (regionalState.status === "online" || regionalState.status === "loading")) {
        activeMeta = regionalState.year === 2024 ? IMAGERY_PROVIDERS.s2cloudless2024 : IMAGERY_PROVIDERS.s2cloudless2025;
        activeDate = activeMeta.observationDate;
        activeStatus = regionalState.status === "online" ? "online" : "loading";
        if (tier === "district" && !arcgisToken) {
          fallbackNote = "Showing 10 m Sentinel-2 native imagery (capped at level 14). Sub-meter ArcGIS World Imagery requires VITE_ARCGIS_API_KEY.";
        } else if (tier === "district" && arcgisState.status === "auth_failed") {
          fallbackNote = "ArcGIS API key rejected (401/403). Fell back to Sentinel-2 10 m imagery.";
        } else if (regionalState.year === 2024) {
          fallbackNote = "Sentinel-2 2025 unavailable; fell back to 2024 annual mosaic.";
        }
      } else if (tier !== "global" && regionalState.status === "unavailable") {
        activeMeta = IMAGERY_PROVIDERS.bluemarble;
        activeDate = IMAGERY_PROVIDERS.bluemarble.observationDate;
        activeStatus = "unavailable";
        fallbackNote = regionalState.error || "High-resolution Sentinel-2 mosaic unavailable; showing NASA Blue Marble.";
      }
    }

    if (overlayLayer === "sentinel2_scene" && sceneStatus.state === "unavailable") {
      fallbackNote = sceneStatus.error || "No recent low-cloud Sentinel-2 scene available for this area; showing basemap underneath.";
    } else if (overlayLayer === "daily_swath" && dailyStatus.state === "unavailable") {
      fallbackNote = dailyStatus.error || "Daily NASA GIBS swath unavailable; showing basemap underneath.";
    }

    onImageryMeta?.({
      tier,
      altitudeMeters,
      activeSourceId: activeMeta.id,
      activeSourceName: activeMeta.shortName,
      activeFullName: activeMeta.name,
      activeResolution: activeMeta.resolution,
      activeDate,
      activeLicense: activeMeta.license,
      activeCredit: activeMeta.credit,
      activeStatus,
      pendingTiles,
      fallbackNote,
      arcgisConfigured: arcgisState.configured,
      arcgisStatus: arcgisState.status,
      regionalStatus: regionalState.status,
      regionalYear: regionalState.year,
      dailyState: dailyStatus.state,
      dailyDate: dailyStatus.meta?.date || "",
      dailyName: dailyStatus.meta?.name || "",
      dailyIsArchive: Boolean(dailyStatus.meta?.isArchive),
      dailyError: dailyStatus.error,
      sceneState: sceneStatus.state,
      sceneMeta: sceneStatus.meta,
      sceneError: sceneStatus.error,
      // Backward-compatible fields
      baseSource: activeMeta.name,
      activeLayer: overlayLayer,
      modisDate: dailyStatus.meta?.date || "",
      modisState: dailyStatus.state,
    });
  }, [
    tier,
    altitudeMeters,
    overlayLayer,
    imageryStatus,
    pendingTiles,
    regionalState,
    arcgisState,
    dailyStatus,
    sceneStatus,
    onImageryMeta,
  ]);

  // Toggle camera zoom & spin cleanly when switching between intro, transition, and dashboard.
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return;
    const controller = viewer.scene.screenSpaceCameraController;
    if (mode === "dashboard") {
      inKarnatakaRef.current = true;
      spinEnabledRef.current = false;
      controller.enableInputs = true;
      controller.enableZoom = true;
      controller.enableRotate = true;
      controller.enableTilt = true;
      controller.enableLook = true;
      controller.minimumZoomDistance = arcgisToken ? 1500 : 12000;
      controller.maximumZoomDistance = 32000000;
      if (polySourceRef.current) polySourceRef.current.show = true;
      if (borderSourceRef.current) borderSourceRef.current.show = true;
      viewer.scene.requestRender();
    } else if (mode === "intro") {
      inKarnatakaRef.current = false;
      controller.enableZoom = false;
      if (!isFlightRunningRef.current) {
        spinEnabledRef.current = !reducedMotionRef.current;
      }
      if (polySourceRef.current) polySourceRef.current.show = false;
      if (borderSourceRef.current) borderSourceRef.current.show = false;
      setHoveredDistrict("");
      viewer.scene.requestRender();
    }
  }, [mode, viewerEpoch]);

  useImperativeHandle(ref, () => ({
    startKarnatakaFlight: options => startFlightRef.current?.(options),
    resetToKarnataka: () => resetCameraRef.current?.(),
    focusDistrict: name => focusDistrictRef.current?.(name),
    replayIntroFlight: () => replayCameraRef.current?.(),
  }), []);

  // Create EXACTLY ONE persistent Cesium Viewer (StrictMode-safe via setTimeout(0)).
  useEffect(() => {
    let active = true;
    let viewer = null;
    const timers = new Set();
    const removeListeners = [];
    let wheelIntent = 0;
    let wheelTimer = null;

    const schedule = (callback, delay) => {
      const id = window.setTimeout(() => {
        timers.delete(id);
        if (active) callback();
      }, delay);
      timers.add(id);
      return id;
    };

    const fail = error => {
      if (!active) return;
      console.error("Field Shift Cesium Earth scene failed.", error);
      setFailure(error?.message || "The Earth scene could not be initialized.");
    };

    const initializeViewer = () => {
      if (!active || !globeRef.current) return;
      try {
        if (viewerRef.current && !viewerRef.current.isDestroyed()) return;

        // Prevent main-thread image decode stalls from bursting 18 concurrent tile requests.
        if (RequestScheduler) {
          RequestScheduler.maximumRequestsPerServer = 8;
          RequestScheduler.maximumRequests = 24;
        }

        viewer = new Viewer(globeRef.current, {
          animation: false,
          baseLayerPicker: false,
          fullscreenButton: false,
          geocoder: false,
          homeButton: false,
          infoBox: false,
          navigationHelpButton: false,
          sceneModePicker: false,
          selectionIndicator: false,
          timeline: false,
          shouldAnimate: true,
          requestRenderMode: true,
          maximumRenderTimeChange: Infinity,
          baseLayer: false,
          terrainProvider: new EllipsoidTerrainProvider(),
          contextOptions: {
            webgl: {
              powerPreference: "high-performance",
              antialias: true,
              preserveDrawingBuffer: false,
            },
          },
        });
        viewerRef.current = viewer;

        // Crisp + smooth RTX 3050 profile: FXAA replaces expensive 4x MSAA, dynamic SSE sharpens on settle.
        viewer.resolutionScale = Math.min(window.devicePixelRatio || 1, 1.35);
        viewer.scene.backgroundColor = Color.fromCssColorString("#030812");
        viewer.scene.globe.enableLighting = false;
        viewer.scene.globe.baseColor = Color.fromCssColorString("#061624");
        viewer.scene.globe.maximumScreenSpaceError = 1.5;
        viewer.scene.globe.tileCacheSize = 220;
        viewer.scene.globe.loadingDescendantLimit = 20;
        viewer.scene.globe.preloadAncestors = true;
        viewer.scene.globe.preloadSiblings = false;
        viewer.scene.globe.showGroundAtmosphere = true;
        if ("msaaSamples" in viewer.scene) {
          viewer.scene.msaaSamples = 1;
        }
        if (viewer.scene.postProcessStages?.fxaa) {
          viewer.scene.postProcessStages.fxaa.enabled = true;
        }
        viewer.scene.fog.enabled = true;
        viewer.scene.fog.density = 0.0001;
        if (viewer.scene.skyAtmosphere) {
          viewer.scene.skyAtmosphere.show = true;
          viewer.scene.skyAtmosphere.brightnessShift = -0.05;
        }
        if (viewer.scene.skyBox) {
          viewer.scene.skyBox.show = true;
        }

        const cameraController = viewer.scene.screenSpaceCameraController;
        cameraController.enableInputs = true;
        cameraController.enableRotate = true;
        cameraController.enableTilt = true;
        cameraController.enableLook = true;
        cameraController.enableZoom = modeRef.current === "dashboard";
        cameraController.minimumZoomDistance = arcgisToken ? 1500 : 12000;
        cameraController.maximumZoomDistance = 32000000;

        // Track camera motion for dynamic SSE + throttled altitude/tier updates (avoids React churn while dragging).
        let lastReportedAlt = 0;
        let lastAltUpdateMs = 0;
        let isCameraMoving = false;
        let isPointerDown = false;
        let lastPickMs = 0;
        let pickRafId = 0;
        let pendingPickPos = null;

        const evaluateCameraTier = (forceAltitude = false) => {
          if (!active || viewer.isDestroyed()) return;
          const height = viewer.camera.positionCartographic?.height;
          if (!Number.isFinite(height)) return;
          const nextTier = getImageryTier(height, tierRef.current);
          if (nextTier !== tierRef.current) {
            tierRef.current = nextTier;
            setTier(nextTier);
            syncLayerVisibility.current?.();
          }
          const now = performance.now();
          if (forceAltitude || (now - lastAltUpdateMs > 320 && Math.abs(height - lastReportedAlt) > Math.max(12000, lastReportedAlt * 0.1))) {
            lastAltUpdateMs = now;
            lastReportedAlt = height;
            setAltitudeMeters(Math.round(height));
          }
        };

        const handleMoveStart = () => {
          isCameraMoving = true;
          // Relax SSE slightly while in motion for silky 60 fps, then snap crisp to 1.5 when settled.
          viewer.scene.globe.maximumScreenSpaceError = 2.4;
        };
        const handleMoveEnd = () => {
          isCameraMoving = false;
          viewer.scene.globe.maximumScreenSpaceError = 1.5;
          evaluateCameraTier(true);
          viewer.scene.requestRender();
        };

        viewer.camera.percentageChanged = 0.06;
        removeListeners.push(viewer.camera.moveStart.addEventListener(handleMoveStart));
        removeListeners.push(viewer.camera.changed.addEventListener(() => evaluateCameraTier(false)));
        removeListeners.push(viewer.camera.moveEnd.addEventListener(handleMoveEnd));

        const initialKarnataka = computeCollectionCenter(dataRef.current);
        viewer.camera.lookAtTransform(Matrix4.IDENTITY);
        viewer.camera.setView({
          destination: modeRef.current === "dashboard"
            ? Cartesian3.fromDegrees(initialKarnataka.longitude, initialKarnataka.latitude, initialKarnataka.height)
            : Cartesian3.fromDegrees(EARTH_HOME.longitude, EARTH_HOME.latitude, EARTH_HOME.height),
          orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
        });
        evaluateCameraTier();
        inKarnatakaRef.current = modeRef.current === "dashboard";
        spinEnabledRef.current = modeRef.current === "intro" && !reducedMotionRef.current;

        const renderListener = viewer.scene.renderError.addEventListener((_scene, error) => fail(error));
        removeListeners.push(renderListener);

        const contextLostListener = event => {
          console.error("Field Shift Cesium WebGL context lost", {
            webglVersion: viewer?.scene?.context?.webgl2 ? 2 : 1,
            resolutionScale: viewer?.resolutionScale,
            statusMessage: event?.statusMessage || "No browser status message",
          });
          fail(new Error("The browser lost the Cesium WebGL context. Retry to recover."));
        };
        viewer.canvas.addEventListener("webglcontextlost", contextLostListener);
        removeListeners.push(() => viewer?.canvas?.removeEventListener("webglcontextlost", contextLostListener));

        const spinListener = viewer.scene.preRender.addEventListener(() => {
          if (active && spinEnabledRef.current && !isFlightRunningRef.current && modeRef.current === "intro") {
            viewer.camera.rotate(Cartesian3.UNIT_Z, 0.00018);
            viewer.scene.requestRender();
          }
        });
        removeListeners.push(spinListener);

        const revealDistricts = () => {
          const polySource = polySourceRef.current;
          const borderSource = borderSourceRef.current;
          if (!polySource || !borderSource) {
            isFlightRunningRef.current = false;
            inKarnatakaRef.current = true;
            setPhase("KARNATAKA · DISTRICTS IN VIEW");
            cameraController.enableInputs = true;
            cameraController.enableZoom = true;
            onCompleteRef.current?.();
            return;
          }
          polySource.show = true;
          borderSource.show = true;
          const polyEntities = polySource.entities.values;
          const borderEntities = borderSource.entities.values;
          if (reducedMotionRef.current) {
            polyEntities.forEach(entity => { entity.show = true; });
            borderEntities.forEach(entity => { entity.show = true; });
            isFlightRunningRef.current = false;
            inKarnatakaRef.current = true;
            setPhase("KARNATAKA · DISTRICTS IN VIEW");
            cameraController.enableInputs = true;
            cameraController.enableZoom = true;
            viewer.scene.requestRender();
            onCompleteRef.current?.();
            return;
          }
          const byKey = new Map();
          polyEntities.forEach(entity => {
            entity.show = false;
            const key = normalizeDistrict(canonicalDistrict(getEntityDistrictName(entity, viewer.clock.currentTime)));
            if (!byKey.has(key)) byKey.set(key, { polys: [], borders: [] });
            byKey.get(key).polys.push(entity);
          });
          borderEntities.forEach(entity => {
            entity.show = false;
            const key = entity._districtKey;
            if (key) {
              if (!byKey.has(key)) byKey.set(key, { polys: [], borders: [] });
              byKey.get(key).borders.push(entity);
            }
          });
          const keys = Array.from(byKey.keys());
          const stepMs = 26;
          keys.forEach((key, index) => {
            schedule(() => {
              if (!active || viewer.isDestroyed()) return;
              const group = byKey.get(key);
              group?.polys.forEach(e => { e.show = true; });
              group?.borders.forEach(e => { e.show = true; });
              viewer.scene.requestRender();
            }, index * stepMs);
          });
          schedule(() => {
            if (!active || viewer.isDestroyed()) return;
            applyDistrictStyles(
              polySource,
              borderSource,
              selectedDistrictRef.current,
              hoveredDistrictRef.current,
              viewer.clock.currentTime,
              agriOverlayRef.current,
              agriOverlayDataRef.current
            );
            isFlightRunningRef.current = false;
            inKarnatakaRef.current = true;
            setPhase("KARNATAKA · DISTRICTS IN VIEW");
            cameraController.enableInputs = true;
            cameraController.enableZoom = true;
            viewer.scene.requestRender();
            onCompleteRef.current?.();
          }, keys.length * stepMs + 260);
        };
        revealBoundariesRef.current = revealDistricts;

        const completeIntro = () => {
          if (!active || viewer.isDestroyed()) return;
          evaluateCameraTier();
          cameraController.enableInputs = true;
          cameraController.enableZoom = true;
          setPhase("KARNATAKA · DISTRICTS IN VIEW");
          inKarnatakaRef.current = true;
          revealDistricts();
        };

        const flyToKarnatakaStage = (fast = false) => {
          if (!active || viewer.isDestroyed()) return;
          const target = computeCollectionCenter(dataRef.current);
          setPhase("KARNATAKA · DISTRICT APPROACH");
          cameraController.enableInputs = false;
          viewer.camera.lookAtTransform(Matrix4.IDENTITY);
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(target.longitude, target.latitude, target.height),
            duration: reducedMotionRef.current ? 0 : (fast ? 1.45 : 2.6),
            orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: completeIntro,
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                cameraController.enableInputs = true;
              }
            },
          });
          viewer.scene.requestRender();
        };

        const startDestinationFlight = ({ fast = false } = {}) => {
          if (!active || viewer.isDestroyed()) return false;
          viewer.camera.cancelFlight();
          viewer.camera.lookAtTransform(Matrix4.IDENTITY);
          isFlightRunningRef.current = true;
          spinEnabledRef.current = false;
          cameraController.enableInputs = false;
          cameraController.enableZoom = false;
          setPhase("INDIA · ORBITAL APPROACH");

          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(INDIA_APPROACH.longitude, INDIA_APPROACH.latitude, INDIA_APPROACH.height),
            duration: reducedMotionRef.current ? 0 : (fast ? 1.35 : 2.45),
            maximumHeight: 28000000,
            orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: () => {
              if (!active || viewer.isDestroyed()) return;
              flyToKarnatakaStage(fast);
            },
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                cameraController.enableInputs = true;
              }
            },
          });
          viewer.scene.requestRender();
          return true;
        };

        const resetToKarnataka = () => {
          if (!active || viewer.isDestroyed()) return;
          const target = computeCollectionCenter(dataRef.current);
          viewer.camera.cancelFlight();
          viewer.camera.lookAtTransform(Matrix4.IDENTITY);
          isFlightRunningRef.current = true;
          cameraController.enableInputs = false;
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(target.longitude, target.latitude, target.height),
            duration: reducedMotionRef.current ? 0 : 1.35,
            orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                evaluateCameraTier();
                cameraController.enableInputs = true;
                cameraController.enableZoom = true;
              }
            },
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                cameraController.enableInputs = true;
                cameraController.enableZoom = true;
              }
            },
          });
          viewer.scene.requestRender();
        };

        const focusDistrict = name => {
          if (!active || viewer.isDestroyed()) return;
          const target = findDistrictTarget(dataRef.current, name || selectedDistrictRef.current);
          if (!target) {
            resetToKarnataka();
            return;
          }
          viewer.camera.cancelFlight();
          viewer.camera.lookAtTransform(Matrix4.IDENTITY);
          isFlightRunningRef.current = true;
          cameraController.enableInputs = false;
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(target.longitude, target.latitude, target.height),
            duration: reducedMotionRef.current ? 0 : 1.25,
            orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                evaluateCameraTier();
                cameraController.enableInputs = true;
                cameraController.enableZoom = true;
              }
            },
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                cameraController.enableInputs = true;
                cameraController.enableZoom = true;
              }
            },
          });
          viewer.scene.requestRender();
        };

        const replayCamera = () => {
          if (!active || viewer.isDestroyed()) return;
          viewer.camera.cancelFlight();
          viewer.camera.lookAtTransform(Matrix4.IDENTITY);
          isFlightRunningRef.current = true;
          inKarnatakaRef.current = false;
          spinEnabledRef.current = false;
          setHoveredDistrict("");
          if (polySourceRef.current) polySourceRef.current.show = false;
          if (borderSourceRef.current) borderSourceRef.current.show = false;
          cameraController.enableInputs = false;
          cameraController.enableZoom = false;
          setPhase("ASCENDING TO ORBIT");
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(EARTH_HOME.longitude, EARTH_HOME.latitude, EARTH_HOME.height),
            duration: reducedMotionRef.current ? 0 : 2.1,
            maximumHeight: 28000000,
            orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: () => {
              if (!active || viewer.isDestroyed()) return;
              isFlightRunningRef.current = false;
              evaluateCameraTier();
              spinEnabledRef.current = !reducedMotionRef.current;
              cameraController.enableInputs = true;
              setPhase("ORBITAL SURVEY");
              viewer.scene.requestRender();
            },
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                isFlightRunningRef.current = false;
                cameraController.enableInputs = true;
                setPhase("ORBITAL SURVEY");
              }
            },
          });
          viewer.scene.requestRender();
        };

        startFlightRef.current = startDestinationFlight;
        resetCameraRef.current = resetToKarnataka;
        focusDistrictRef.current = focusDistrict;
        replayCameraRef.current = replayCamera;

        const resolvePickedDistrict = position => {
          const picked = viewer.scene.pick(position);
          const entity = picked?.id;
          if (!entity) return "";
          if (entity._districtName) return entity._districtName;
          if (polySourceRef.current?.entities?.contains(entity)) {
            return getEntityDistrictName(entity, viewer.clock.currentTime);
          }
          if (borderSourceRef.current?.entities?.contains(entity)) {
            return entity._districtName || "";
          }
          return "";
        };

        const clickHandler = movement => {
          if (!active || modeRef.current === "intro" || viewer.isDestroyed()) return;
          const name = resolvePickedDistrict(movement.position);
          if (name) {
            districtSelectRef.current?.(canonicalDistrict(name));
          }
        };
        viewer.screenSpaceEventHandler.setInputAction(clickHandler, ScreenSpaceEventType.LEFT_CLICK);
        removeListeners.push(() => {
          if (!viewer.isDestroyed()) viewer.screenSpaceEventHandler.removeInputAction(ScreenSpaceEventType.LEFT_CLICK);
        });

        const updateTooltipPosition = (x, y) => {
          hoverPosRef.current.x = x;
          hoverPosRef.current.y = y;
          const el = hoverTooltipRef.current;
          if (el) {
            el.style.transform = `translate3d(${x + 14}px, ${y - 12}px, 0) translateY(-100%)`;
          }
        };

        const runThrottledPick = () => {
          pickRafId = 0;
          if (!active || viewer.isDestroyed() || modeRef.current !== "dashboard") return;
          if (isPointerDown || isCameraMoving || isFlightRunningRef.current || !pendingPickPos) return;
          const now = performance.now();
          if (now - lastPickMs < 75) {
            pickRafId = window.requestAnimationFrame(runThrottledPick);
            return;
          }
          lastPickMs = now;
          const pos = pendingPickPos;
          const name = resolvePickedDistrict(pos);
          const canonical = name ? canonicalDistrict(name) : "";
          viewer.canvas.style.cursor = canonical ? "pointer" : "grab";
          if (canonical !== hoveredDistrictRef.current) {
            hoveredDistrictRef.current = canonical;
            applyDistrictStyles(
              polySourceRef.current,
              borderSourceRef.current,
              selectedDistrictRef.current,
              canonical,
              viewer.clock.currentTime,
              agriOverlayRef.current,
              agriOverlayDataRef.current
            );
            setHoveredDistrict(canonical);
            viewer.scene.requestRender();
          }
          if (canonical) {
            updateTooltipPosition(pos.x, pos.y);
          }
        };

        const moveHandler = movement => {
          if (!active || modeRef.current !== "dashboard" || viewer.isDestroyed()) {
            if (hoveredDistrictRef.current) {
              hoveredDistrictRef.current = "";
              setHoveredDistrict("");
            }
            return;
          }
          // Skip expensive synchronous WebGL scene.pick() while panning/dragging/flying!
          if (isPointerDown || isCameraMoving || isFlightRunningRef.current) return;
          pendingPickPos = movement.endPosition;
          if (hoveredDistrictRef.current) {
            updateTooltipPosition(movement.endPosition.x, movement.endPosition.y);
          }
          if (!pickRafId) {
            pickRafId = window.requestAnimationFrame(runThrottledPick);
          }
        };
        viewer.screenSpaceEventHandler.setInputAction(moveHandler, ScreenSpaceEventType.MOUSE_MOVE);
        removeListeners.push(() => {
          if (pickRafId) window.cancelAnimationFrame(pickRafId);
          if (!viewer.isDestroyed()) viewer.screenSpaceEventHandler.removeInputAction(ScreenSpaceEventType.MOUSE_MOVE);
        });

        const handlePointerDown = () => {
          isPointerDown = true;
          if (!isFlightRunningRef.current && modeRef.current === "intro") {
            spinEnabledRef.current = false;
          }
        };
        const handlePointerUp = () => {
          isPointerDown = false;
        };
        const handleWheel = event => {
          if (modeRef.current !== "intro") return;
          event.preventDefault();
          if (isFlightRunningRef.current) return;
          const delta = Math.abs(event.deltaY);
          if (event.deltaY > 0 || event.ctrlKey) {
            wheelIntent += Math.min(delta, 180);
            window.clearTimeout(wheelTimer);
            wheelTimer = window.setTimeout(() => { wheelIntent = 0; }, 750);
            if (wheelIntent >= 160) {
              wheelIntent = 0;
              startDestinationFlight();
            }
          }
        };

        viewer.canvas.addEventListener("pointerdown", handlePointerDown);
        window.addEventListener("pointerup", handlePointerUp);
        window.addEventListener("pointercancel", handlePointerUp);
        viewer.canvas.addEventListener("wheel", handleWheel, { passive: false });
        removeListeners.push(() => viewer.canvas.removeEventListener("pointerdown", handlePointerDown));
        removeListeners.push(() => window.removeEventListener("pointerup", handlePointerUp));
        removeListeners.push(() => window.removeEventListener("pointercancel", handlePointerUp));
        removeListeners.push(() => viewer.canvas.removeEventListener("wheel", handleWheel));
        removeListeners.push(() => window.clearTimeout(wheelTimer));

        setViewerEpoch(value => value + 1);
      } catch (error) {
        fail(error);
      }
    };

    const initializationTimer = window.setTimeout(initializeViewer, 0);

    return () => {
      active = false;
      window.clearTimeout(initializationTimer);
      window.clearTimeout(pendingFlushRef.current);
      timers.forEach(window.clearTimeout);
      timers.clear();
      startFlightRef.current = null;
      resetCameraRef.current = null;
      focusDistrictRef.current = null;
      replayCameraRef.current = null;
      revealBoundariesRef.current = null;
      removeListeners.forEach(remove => remove?.());
      if (viewer && typeof viewer.isDestroyed === "function" && !viewer.isDestroyed()) {
        viewer.camera.cancelFlight();
        if (viewerRef.current === viewer) viewerRef.current = null;
        viewer.destroy();
      }
      polySourceRef.current = null;
      borderSourceRef.current = null;
      lastGeoDataRef.current = null;
      regionalLayerRef.current = null;
      arcgisLayerRef.current = null;
      dailyLayerRef.current = null;
      sceneLayerRef.current = null;
    };
  }, [attempt]);

  // Reactively load Karnataka 31 district polygons + crisp polyline borders whenever geoData arrives.
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed() || !geoData) return undefined;
    if (lastGeoDataRef.current === geoData && polySourceRef.current && borderSourceRef.current) return undefined;

    let active = true;
    const prevPoly = polySourceRef.current;
    const prevBorder = borderSourceRef.current;

    // Visually identical display copy (~92% fewer vertices than the 374k-vertex source GeoJSON).
    // Source geoData remains untouched for exact bounds & scientific analysis.
    const displayGeoData = simplifyGeoJsonForDisplay(geoData, 0.0006);

    GeoJsonDataSource.load(displayGeoData, {
      clampToGround: false,
      stroke: Color.fromCssColorString("#75f4b4"),
      strokeWidth: 1.5,
      fill: Color.fromCssColorString("#30d9a0").withAlpha(0.025),
    }).then(polySource => {
      if (!active || viewer.isDestroyed()) {
        if (typeof polySource.destroy === "function" && !polySource.isDestroyed?.()) polySource.destroy();
        return;
      }

      if (prevPoly && viewer.dataSources.contains(prevPoly)) viewer.dataSources.remove(prevPoly, true);
      if (prevBorder && viewer.dataSources.contains(prevBorder)) viewer.dataSources.remove(prevBorder, true);

      const borderSource = new CustomDataSource("karnataka-district-borders");
      const features = displayGeoData?.features || [];

      for (const feature of features) {
        const rawName = getFeatureName(feature);
        const name = canonicalDistrict(rawName);
        const key = normalizeDistrict(name);
        const rings = extractOuterRings(feature.geometry);
        for (const ring of rings) {
          if (!ring || ring.length < 3) continue;
          const positions = [];
          for (const coord of ring) {
            if (Array.isArray(coord) && Number.isFinite(coord[0]) && Number.isFinite(coord[1])) {
              positions.push(Cartesian3.fromDegrees(coord[0], coord[1], 1200));
            }
          }
          if (positions.length >= 2) {
            const lineEntity = borderSource.entities.add({
              name,
              polyline: {
                positions,
                width: 1.45,
                material: LINE_MAT_DEFAULT,
              },
            });
            lineEntity._districtName = name;
            lineEntity._districtKey = key;
            lineEntity._styleKey = "default";
          }
        }
        const bounds = computeFeatureBounds(feature);
        if (bounds) {
          const labelEntity = borderSource.entities.add({
            name: `${name} label`,
            position: Cartesian3.fromDegrees(bounds.lon, bounds.lat, 3500),
            label: {
              text: name.toUpperCase(),
              font: "700 11px Inter, system-ui, sans-serif",
              style: LabelStyle.FILL_AND_OUTLINE,
              fillColor: Color.fromCssColorString("#e9fff7"),
              outlineColor: Color.fromCssColorString("#04151c"),
              outlineWidth: 3,
              showBackground: true,
              backgroundColor: Color.fromCssColorString("#061b24").withAlpha(0.82),
              backgroundPadding: new Cartesian2(7, 4),
              verticalOrigin: VerticalOrigin.CENTER,
              disableDepthTestDistance: Number.POSITIVE_INFINITY,
              show: false,
            },
          });
          labelEntity._districtName = name;
          labelEntity._districtKey = key;
        }
      }

      polySourceRef.current = polySource;
      borderSourceRef.current = borderSource;
      lastGeoDataRef.current = geoData;

      const visibleNow = modeRef.current === "dashboard" || inKarnatakaRef.current;
      polySource.show = visibleNow;
      borderSource.show = visibleNow;

      viewer.dataSources.add(polySource);
      viewer.dataSources.add(borderSource);
      applyDistrictStyles(
        polySource,
        borderSource,
        selectedDistrictRef.current,
        hoveredDistrictRef.current,
        viewer.clock.currentTime,
        agriOverlayRef.current,
        agriOverlayDataRef.current
      );
      viewer.scene.requestRender();
    }).catch(error => {
      console.error("Could not load Karnataka district boundaries into Cesium:", error);
    });

    return () => { active = false; };
  }, [geoData, viewerEpoch]);

  // Update active highlight & agricultural overlay fill whenever selection or overlay data changes.
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return;
    applyDistrictStyles(
      polySourceRef.current,
      borderSourceRef.current,
      selectedDistrict,
      hoveredDistrictRef.current,
      viewer.clock.currentTime,
      agriOverlay,
      agriOverlayData
    );
    viewer.scene.requestRender();
  }, [selectedDistrict, agriOverlay, agriOverlayData, viewerEpoch]);

  // Smoothly fly camera to the selected district in dashboard mode.
  useEffect(() => {
    const previous = previousSelectedRef.current;
    previousSelectedRef.current = selectedDistrict;
    if (mode !== "dashboard" || previous === selectedDistrict) return;
    focusDistrictRef.current?.(selectedDistrict);
  }, [selectedDistrict, mode]);

  // Trigger replay camera flight back out to full Earth.
  useEffect(() => {
    if (!replayKey) return;
    replayCameraRef.current?.();
  }, [replayKey]);

  // Mount multi-resolution base imagery stack:
  // 0: NASA Blue Marble (global Earth intro, always-on fallback)
  // 1: EOX Sentinel-2 Cloudless 2025 (regional 10 m native, auto-falls back to 2024 on failure)
  // 2: ArcGIS World Imagery (district sub-meter, ONLY if VITE_ARCGIS_API_KEY is configured)
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;

    let active = true;
    const managedLayers = [];
    const removeListeners = [];
    const removeRenderConfirmations = new Set();
    const firstRenderSeen = new Set();
    let regionalYear = 2025;
    let regionalFallbackTried = false;

    const bumpPending = delta => {
      pendingCountRef.current = Math.max(0, pendingCountRef.current + delta);
      if (pendingFlushRef.current) return;
      pendingFlushRef.current = window.setTimeout(() => {
        pendingFlushRef.current = null;
        if (active) setPendingTiles(pendingCountRef.current);
      }, 240);
    };

    const markRenderedOnce = (sourceId, onConfirmed) => {
      if (firstRenderSeen.has(sourceId)) return;
      firstRenderSeen.add(sourceId);
      const removeRender = viewer.scene.postRender.addEventListener(() => {
        removeRender?.();
        removeRenderConfirmations.delete(removeRender);
        if (!active || viewer.isDestroyed()) return;
        onConfirmed();
      });
      removeRenderConfirmations.add(removeRender);
    };

    setImageryStatus("loading");
    setImageryMessage("");
    setRegionalState({ status: "standby", year: 2025, error: "" });
    setArcgisState({
      configured: Boolean(arcgisToken),
      status: arcgisToken ? "standby" : "not_configured",
      error: "",
    });

    // Layer 0: NASA Blue Marble Next Generation (global base)
    try {
      const baseProvider = createBlueMarbleProvider({
        onPendingChange: bumpPending,
        onTileLoaded: () => {
          markRenderedOnce("bluemarble", () => {
            setImageryStatus("online");
            setImageryMessage("");
          });
        },
        onTileError: ({ consecutiveFailures }) => {
          if (!active) return;
          if (!firstRenderSeen.has("bluemarble") && consecutiveFailures >= 2) {
            setImageryStatus("unavailable");
            setImageryMessage("NASA Blue Marble tiles could not be loaded.");
          }
        },
      });
      const baseLayer = viewer.imageryLayers.addImageryProvider(baseProvider, 0);
      baseLayer.show = true;
      baseLayer.alpha = 1;
      baseLayer.brightness = 1.08;
      baseLayer.contrast = 1.06;
      managedLayers.push(baseLayer);

      removeListeners.push(baseProvider.errorEvent.addEventListener(error => {
        if (!active) return;
        console.warn("NASA Blue Marble tile warning", error);
      }));
    } catch (error) {
      if (active) {
        setImageryStatus("unavailable");
        setImageryMessage(error?.message || "NASA Blue Marble imagery could not be initialized.");
      }
    }

    // Layer 1: EOX Sentinel-2 Cloudless (10 m native, levels 5–14)
    const mountRegionalLayer = year => {
      if (!active || viewer.isDestroyed()) return;
      regionalYear = year;
      if (regionalLayerRef.current && viewer.imageryLayers.contains(regionalLayerRef.current)) {
        viewer.imageryLayers.remove(regionalLayerRef.current, true);
        regionalLayerRef.current = null;
      }

      const regionalProvider = createRegionalSentinelProvider(year, {
        onPendingChange: bumpPending,
        onTileLoaded: () => {
          markRenderedOnce(`s2-${year}`, () => {
            setRegionalState({ status: "online", year, error: "" });
            setImageryStatus("online");
          });
        },
        onTileError: ({ consecutiveFailures }) => {
          if (!active) return;
          if (consecutiveFailures >= 6 && !regionalFallbackTried && year === 2025) {
            regionalFallbackTried = true;
            console.warn("Sentinel-2 Cloudless 2025 failed repeatedly; falling back to 2024 mosaic.");
            mountRegionalLayer(2024);
          } else if (consecutiveFailures >= 6 && !firstRenderSeen.has(`s2-${year}`)) {
            setRegionalState({
              status: "unavailable",
              year,
              error: `EOX Sentinel-2 Cloudless (${year}) tiles could not be loaded.`,
            });
          }
        },
      });

      const layerIndex = Math.min(1, viewer.imageryLayers.length);
      const regionalLayer = viewer.imageryLayers.addImageryProvider(regionalProvider, layerIndex);
      regionalLayer.alpha = 1;
      regionalLayer.brightness = 1.04;
      regionalLayer.contrast = 1.08;
      regionalLayer.saturation = 1.05;
      regionalLayer.show = overlayLayerRef.current !== "bluemarble" && tierRef.current !== "global";
      regionalLayerRef.current = regionalLayer;
      managedLayers.push(regionalLayer);

      removeListeners.push(regionalProvider.errorEvent.addEventListener(error => {
        if (!active) return;
        console.warn(`Sentinel-2 Cloudless ${year} tile warning`, error);
      }));
      viewer.scene.requestRender();
    };

    try {
      mountRegionalLayer(regionalYear);
    } catch (error) {
      if (active) {
        setRegionalState({ status: "unavailable", year: 2025, error: error?.message || "Sentinel-2 layer failed." });
      }
    }

    // Layer 2: ArcGIS World Imagery (optional, only when VITE_ARCGIS_API_KEY is configured)
    if (arcgisToken) {
      try {
        const arcgisProvider = createArcgisProvider(arcgisToken, {
          onPendingChange: bumpPending,
          onTileLoaded: () => {
            markRenderedOnce("arcgis", () => {
              setArcgisState({ configured: true, status: "online", error: "" });
              setImageryStatus("online");
            });
          },
          onAuthError: ({ status }) => {
            if (!active) return;
            console.warn(`ArcGIS World Imagery rejected API key (HTTP ${status}); falling back to Sentinel-2.`);
            if (arcgisLayerRef.current) arcgisLayerRef.current.show = false;
            setArcgisState({
              configured: true,
              status: "auth_failed",
              error: `ArcGIS key rejected (HTTP ${status}).`,
            });
            viewer.scene.requestRender();
          },
          onTileError: ({ consecutiveFailures }) => {
            if (!active) return;
            if (consecutiveFailures >= 6 && !firstRenderSeen.has("arcgis")) {
              if (arcgisLayerRef.current) arcgisLayerRef.current.show = false;
              setArcgisState({
                configured: true,
                status: "unavailable",
                error: "ArcGIS World Imagery tiles could not be loaded.",
              });
            }
          },
        });

        const arcgisIndex = Math.min(2, viewer.imageryLayers.length);
        const arcgisLayer = viewer.imageryLayers.addImageryProvider(arcgisProvider, arcgisIndex);
        arcgisLayer.alpha = 1;
        arcgisLayer.brightness = 1.04;
        arcgisLayer.contrast = 1.05;
        arcgisLayer.show = overlayLayerRef.current !== "bluemarble" && tierRef.current === "district";
        arcgisLayerRef.current = arcgisLayer;
        managedLayers.push(arcgisLayer);

        removeListeners.push(arcgisProvider.errorEvent.addEventListener(error => {
          if (!active) return;
          console.warn("ArcGIS World Imagery tile warning", error);
        }));
      } catch (error) {
        if (active) {
          setArcgisState({
            configured: true,
            status: "unavailable",
            error: error?.message || "ArcGIS World Imagery failed to initialize.",
          });
        }
      }
    }

    syncLayerVisibility.current?.();
    viewer.scene.requestRender();

    return () => {
      active = false;
      removeListeners.forEach(remove => remove?.());
      removeRenderConfirmations.forEach(remove => remove?.());
      removeRenderConfirmations.clear();
      managedLayers.forEach(layer => {
        if (!viewer.isDestroyed() && viewer.imageryLayers.contains(layer)) {
          viewer.imageryLayers.remove(layer, true);
        }
      });
      regionalLayerRef.current = null;
      arcgisLayerRef.current = null;
    };
  }, [attempt, imageryAttempt, viewerEpoch]);

  // Optional toggleable NASA GIBS daily true-color swath (VIIRS NOAA-20 preferred, MODIS Terra fallback).
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;

    if (overlayLayer !== "daily_swath") {
      if (dailyLayerRef.current && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(dailyLayerRef.current, true);
        dailyLayerRef.current = null;
        viewer.scene.requestRender();
      }
      return undefined;
    }

    const controller = new AbortController();
    let active = true;
    let addedLayer = null;
    let removeError = null;
    setDailyStatus({ state: "loading", meta: null, error: "" });

    resolveGibsDailyLayer(controller.signal).then(meta => {
      if (!active || viewer.isDestroyed()) return;
      const provider = createDailySwathProvider(meta, {
        onPendingChange: delta => {
          pendingCountRef.current = Math.max(0, pendingCountRef.current + delta);
          if (active) setPendingTiles(pendingCountRef.current);
        },
      });
      addedLayer = viewer.imageryLayers.addImageryProvider(provider);
      addedLayer.alpha = 0.9;
      addedLayer.brightness = 1.05;
      dailyLayerRef.current = addedLayer;
      removeError = provider.errorEvent.addEventListener(() => {
        if (active) setDailyStatus({ state: "partial", meta, error: "Some swath tiles unavailable for this date." });
      });
      setDailyStatus({ state: "online", meta, error: "" });
      viewer.scene.requestRender();
    }).catch(error => {
      if (error?.name === "AbortError" || !active) return;
      setDailyStatus({
        state: "unavailable",
        meta: null,
        error: error?.message || "No recent NASA GIBS daily true-color swath is available.",
      });
    });

    return () => {
      active = false;
      controller.abort();
      removeError?.();
      if (addedLayer && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(addedLayer, true);
        if (dailyLayerRef.current === addedLayer) dailyLayerRef.current = null;
        viewer.scene.requestRender();
      }
    };
  }, [overlayLayer, viewerEpoch]);

  // Optional toggleable latest low-cloud Sentinel-2 L2A single scene (Planetary Computer STAC).
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;

    if (overlayLayer !== "sentinel2_scene") {
      if (sceneLayerRef.current && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(sceneLayerRef.current, true);
        sceneLayerRef.current = null;
        viewer.scene.requestRender();
      }
      return undefined;
    }

    const controller = new AbortController();
    let active = true;
    let addedLayer = null;
    let removeError = null;
    const feature = findDistrictFeature(geoData, selectedDistrict);
    const bounds = computeFeatureBounds(feature) || KARNATAKA_DEFAULT_BOUNDS;
    setSceneStatus({ state: "loading", meta: null, error: "" });

    findLatestSentinel2Scene(bounds, { maxCloudCover: 20, lookbackDays: 90, signal: controller.signal })
      .then(scene => {
        if (!active || viewer.isDestroyed()) return;
        if (!scene) {
          setSceneStatus({
            state: "unavailable",
            meta: null,
            error: `No Sentinel-2 L2A scene under 20% cloud cover found for ${selectedDistrict} in the last 90 days.`,
          });
          return;
        }
        const provider = createSentinelSceneProvider(scene, {
          onPendingChange: delta => {
            pendingCountRef.current = Math.max(0, pendingCountRef.current + delta);
            if (active) setPendingTiles(pendingCountRef.current);
          },
          onTileError: ({ consecutiveFailures }) => {
            if (active && consecutiveFailures >= 4) {
              setSceneStatus({
                state: "partial",
                meta: scene,
                error: "Some scene tiles timed out; Sentinel-2 mosaic shows underneath.",
              });
            }
          },
        });
        addedLayer = viewer.imageryLayers.addImageryProvider(provider);
        addedLayer.alpha = 1;
        addedLayer.brightness = 1.02;
        sceneLayerRef.current = addedLayer;
        removeError = provider.errorEvent.addEventListener(() => {
          if (active) {
            setSceneStatus({ state: "partial", meta: scene, error: "Partial scene tiles returned." });
          }
        });
        setSceneStatus({ state: "online", meta: scene, error: "" });
        viewer.scene.requestRender();
      })
      .catch(error => {
        if (error?.name === "AbortError" || !active) return;
        setSceneStatus({
          state: "unavailable",
          meta: null,
          error: error?.message || "Could not reach Microsoft Planetary Computer STAC for recent Sentinel-2 imagery.",
        });
      });

    return () => {
      active = false;
      controller.abort();
      removeError?.();
      if (addedLayer && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(addedLayer, true);
        if (sceneLayerRef.current === addedLayer) sceneLayerRef.current = null;
        viewer.scene.requestRender();
      }
    };
  }, [overlayLayer, selectedDistrict, geoData, viewerEpoch]);

  useEffect(() => {
    if (hoveredDistrict && hoverTooltipRef.current) {
      hoverTooltipRef.current.style.transform = `translate3d(${hoverPosRef.current.x + 14}px, ${hoverPosRef.current.y - 12}px, 0) translateY(-100%)`;
    }
  }, [hoveredDistrict]);

  const retry = () => {
    setFailure("");
    setImageryStatus("loading");
    setPhase("ORBITAL SURVEY");
    setAttempt(value => value + 1);
  };

  return (
    <div className={`earth-intro earth-mode-${mode}`} aria-label="Field Shift Earth mission scene">
      <div className="earth-globe" ref={globeRef} />
      <div className="earth-vignette" aria-hidden="true" />

      {pendingTiles > 0 && mode === "dashboard" && (
        <div className="imagery-progress-pill" role="status" aria-live="polite">
          <LoaderCircle className="loading-spin" size={13} />
          <span>Loading satellite tiles ({pendingTiles})</span>
        </div>
      )}

      {hoveredDistrict && mode === "dashboard" && (
        <div
          ref={hoverTooltipRef}
          className="cesium-hover-tooltip"
          style={{ left: 0, top: 0 }}
          aria-hidden="true"
        >
          <span>{hoveredDistrict}</span>
          <small>Click to inspect</small>
        </div>
      )}

      <div className="mission-copy">
        <p className="mission-kicker"><Radio size={15} /> AGRICULTURAL INTELLIGENCE · 01</p>
        <h1>See your land<br />in a <em>new light.</em></h1>
        <p className="mission-desc">
          From orbit to the field. Explore all 31 districts of Karnataka through real NASA Earth observations and Sentinel-2 10 m satellite imagery.
        </p>
        <div className="mission-phase">
          <span className="phase-dot" />
          <span>{failure ? "SCENE INITIALIZATION FAILED" : phase}</span>
          <span className="phase-rule" />
        </div>
        {failure ? (
          <div className="mission-error" role="alert">
            <p>{failure}</p>
            <div className="mission-error-actions">
              <button className="mission-enter" onClick={retry}><RotateCcw size={15} /> Retry Earth scene</button>
              <button className="mission-skip" onClick={onComplete}>Continue to dashboard</button>
            </div>
          </div>
        ) : (
          <>
            <p className="mission-control-hint">Drag to rotate Earth · scroll down or click below to fly to Karnataka</p>
            <button
              className="mission-enter"
              disabled={phase !== "ORBITAL SURVEY" && phase !== "ASCENDING TO ORBIT"}
              onClick={() => startFlightRef.current?.()}
            >
              Enter Field Shift <ArrowDown size={17} />
            </button>
          </>
        )}
      </div>

      <div className="mission-coordinates">
        <span>15° 19′ N</span>
        <span>76° 28′ E</span>
        <span>EARTH · 3D</span>
      </div>

      <div className="mission-bottom">
        <div className="mission-telemetry">
          <span>DATA STREAM</span>
          <strong>
            {tier === "global"
              ? "NASA GIBS · BLUE MARBLE"
              : tier === "district" && arcgisState.status === "online"
                ? "ARCGIS WORLD IMAGERY"
                : `SENTINEL-2 CLOUDLESS ${regionalState.year} · 10M`}
          </strong>
        </div>
        <div
          title={imageryMessage}
          className={`mission-loading ${imageryStatus === "unavailable" ? "imagery-warning" : ""}`}
        >
          {imageryStatus === "loading" && <LoaderCircle className="loading-spin" size={14} />}
          {failure
            ? "RETRY OR CONTINUE"
            : imageryStatus === "loading"
              ? "IMAGERY LOADING · FLIGHT READY"
              : imageryStatus === "online"
                ? "MULTI-RES IMAGERY READY"
                : "IMAGERY UNAVAILABLE · GLOBE READY"}
        </div>
        {imageryStatus === "unavailable" && (
          <button className="mission-skip" onClick={() => setImageryAttempt(value => value + 1)}>
            Retry imagery
          </button>
        )}
      </div>
    </div>
  );
});

export default EarthIntro;
