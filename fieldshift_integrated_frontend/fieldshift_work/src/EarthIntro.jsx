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
  ScreenSpaceEventType,
  UrlTemplateImageryProvider,
  VerticalOrigin,
  Viewer,
  WebMercatorTilingScheme,
} from "cesium";
import { blueMarbleCredit, blueMarbleTileUrl, gibsCredit, gibsTileUrl, resolveGibsDate } from "./imagery";
import {
  canonicalDistrict,
  computeCollectionCenter,
  computeFeatureBounds,
  extractOuterRings,
  findDistrictTarget,
  getEntityDistrictName,
  getFeatureName,
  normalizeDistrict,
} from "./districtUtils";

const arcgisToken = import.meta.env.VITE_ARCGIS_API_KEY;
const EARTH_HOME = { longitude: 56, latitude: 17, height: 22500000 };
const INDIA_APPROACH = { longitude: 77.5, latitude: 18.8, height: 7800000 };

const smoothCameraEasing = typeof EasingFunction?.CUBIC_IN_OUT === "function"
  ? EasingFunction.CUBIC_IN_OUT
  : value => value * value * (3 - 2 * value);

function createBaseImageryProvider() {
  if (arcgisToken) {
    return {
      sourceName: "ArcGIS World Imagery",
      provider: new UrlTemplateImageryProvider({
        url: `https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?token=${encodeURIComponent(arcgisToken)}`,
        tilingScheme: new WebMercatorTilingScheme(),
        maximumLevel: 19,
        credit: "Esri, Maxar, Earthstar Geographics, and the GIS User Community",
      }),
      urlForTile: (x, y, level) => `ArcGIS tile z=${level}, y=${y}, x=${x}`,
    };
  }
  return {
    sourceName: "NASA GIBS Blue Marble Next Generation",
    provider: new UrlTemplateImageryProvider({
      url: blueMarbleTileUrl(),
      tilingScheme: new WebMercatorTilingScheme(),
      minimumLevel: 0,
      maximumLevel: 8,
      hasAlphaChannel: false,
      credit: blueMarbleCredit,
    }),
    urlForTile: (x, y, level) => blueMarbleTileUrl(level, y, x),
  };
}

function createModisImageryProvider(date) {
  return {
    sourceName: `NASA GIBS MODIS Terra (${date})`,
    provider: new UrlTemplateImageryProvider({
      url: gibsTileUrl(date),
      tilingScheme: new WebMercatorTilingScheme(),
      minimumLevel: 0,
      maximumLevel: 9,
      hasAlphaChannel: false,
      credit: gibsCredit,
    }),
    urlForTile: (x, y, level) => gibsTileUrl(date, level, y, x),
  };
}

// Style both polygon fills and dedicated polyline borders so outlines render crisply
// even on GPUs/browsers where WebGL clamps polygon.outlineWidth to 1px.
function applyDistrictStyles(polySource, borderSource, selectedName, hoveredName, time) {
  const selectedKey = normalizeDistrict(canonicalDistrict(selectedName));
  const hoveredKey = hoveredName ? normalizeDistrict(canonicalDistrict(hoveredName)) : "";

  if (polySource?.entities?.values) {
    for (const entity of polySource.entities.values) {
      if (!entity.polygon) continue;
      const key = normalizeDistrict(canonicalDistrict(getEntityDistrictName(entity, time)));
      const active = key === selectedKey;
      const hovered = !active && hoveredKey && key === hoveredKey;
      entity.polygon.material = new ColorMaterialProperty(
        Color.fromCssColorString(active ? "#19e6a0" : hovered ? "#7ff2cf" : "#8dd4c5")
          .withAlpha(active ? 0.24 : hovered ? 0.14 : 0.045)
      );
      // Use dedicated border polylines for crisp cross-GPU stroke width
      entity.polygon.outline = false;
    }
  }

  if (borderSource?.entities?.values) {
    for (const entity of borderSource.entities.values) {
      const key = entity._districtKey;
      if (!key) continue;
      const active = key === selectedKey;
      const hovered = !active && hoveredKey && key === hoveredKey;
      if (entity.polyline) {
        if (active) {
          entity.polyline.width = 4.2;
          entity.polyline.material = new PolylineGlowMaterialProperty({
            glowPower: 0.28,
            taperPower: 1.0,
            color: Color.fromCssColorString("#56ffd0").withAlpha(0.98),
          });
        } else if (hovered) {
          entity.polyline.width = 2.6;
          entity.polyline.material = new ColorMaterialProperty(
            Color.fromCssColorString("#dcfff4").withAlpha(0.95)
          );
        } else {
          entity.polyline.width = 1.45;
          entity.polyline.material = new ColorMaterialProperty(
            Color.fromCssColorString("#a2e2d2").withAlpha(0.68)
          );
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
    overlayLayer = "bluemarble",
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
  const reducedMotionRef = useRef(reducedMotion);
  const dataRef = useRef(geoData);
  const lastGeoDataRef = useRef(null);
  const isFlightRunningRef = useRef(false);
  const inKarnatakaRef = useRef(mode === "dashboard");
  const modisLayerRef = useRef(null);
  const spinEnabledRef = useRef(mode === "intro" && !reducedMotion);

  const [phase, setPhase] = useState(mode === "dashboard" ? "KARNATAKA · DISTRICTS IN VIEW" : "ORBITAL SURVEY");
  const [imageryStatus, setImageryStatus] = useState("loading");
  const [imageryMessage, setImageryMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [imageryAttempt, setImageryAttempt] = useState(0);
  const [viewerEpoch, setViewerEpoch] = useState(0);
  const [hoverInfo, setHoverInfo] = useState(null);
  const [modisStatus, setModisStatus] = useState({ state: "idle", date: "" });

  useEffect(() => { dataRef.current = geoData; }, [geoData]);
  useEffect(() => { onCompleteRef.current = onComplete; }, [onComplete]);
  useEffect(() => { districtSelectRef.current = onDistrictSelect; }, [onDistrictSelect]);
  useEffect(() => { selectedDistrictRef.current = selectedDistrict; }, [selectedDistrict]);
  useEffect(() => { reducedMotionRef.current = reducedMotion; }, [reducedMotion]);
  useEffect(() => { modeRef.current = mode; }, [mode]);
  useEffect(() => { onImageryStatus?.(imageryStatus); }, [imageryStatus, onImageryStatus]);

  useEffect(() => {
    onImageryMeta?.({
      baseSource: arcgisToken ? "ArcGIS World Imagery" : "NASA GIBS Blue Marble Next Generation",
      activeLayer: overlayLayer === "modis" && modisStatus.state === "online" ? "modis" : "bluemarble",
      modisDate: modisStatus.date || "",
      modisState: modisStatus.state,
    });
  }, [overlayLayer, modisStatus, onImageryMeta]);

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
      controller.minimumZoomDistance = 95000;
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
      setHoverInfo(null);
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
        if (viewerRef.current && !viewerRef.current.isDestroyed()) {
          return;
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
        });
        viewerRef.current = viewer;

        viewer.resolutionScale = Math.min(window.devicePixelRatio || 1, 1.35);
        viewer.scene.backgroundColor = Color.fromCssColorString("#030812");
        // Keep NASA Blue Marble richly illuminated regardless of real-world UTC night side.
        viewer.scene.globe.enableLighting = false;
        viewer.scene.globe.baseColor = Color.fromCssColorString("#061624");
        viewer.scene.globe.maximumScreenSpaceError = 2.0;
        viewer.scene.globe.showGroundAtmosphere = true;
        viewer.scene.fog.enabled = true;
        viewer.scene.fog.density = 0.00012;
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
        cameraController.minimumZoomDistance = 95000;
        cameraController.maximumZoomDistance = 32000000;

        // Initial camera view: full Earth framing India, Arabian Sea & East Africa clearly.
        const initialKarnataka = computeCollectionCenter(dataRef.current);
        viewer.camera.lookAtTransform(Matrix4.IDENTITY);
        viewer.camera.setView({
          destination: modeRef.current === "dashboard"
            ? Cartesian3.fromDegrees(initialKarnataka.longitude, initialKarnataka.latitude, initialKarnataka.height)
            : Cartesian3.fromDegrees(EARTH_HOME.longitude, EARTH_HOME.latitude, EARTH_HOME.height),
          orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
        });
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
            // Boundaries may still be loading from FastAPI; complete transition cleanly without crashing.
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
            applyDistrictStyles(polySource, borderSource, selectedDistrictRef.current, hoveredDistrictRef.current, viewer.clock.currentTime);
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
          // Always cancel any active replay/inertia flight so Enter / Skip / scroll NEVER lands over Africa.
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
          setHoverInfo(null);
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

        const moveHandler = movement => {
          if (!active || modeRef.current !== "dashboard" || viewer.isDestroyed()) {
            if (hoveredDistrictRef.current) {
              hoveredDistrictRef.current = "";
              setHoverInfo(null);
            }
            return;
          }
          const name = resolvePickedDistrict(movement.endPosition);
          const canonical = name ? canonicalDistrict(name) : "";
          viewer.canvas.style.cursor = canonical ? "pointer" : "grab";
          if (canonical !== hoveredDistrictRef.current) {
            hoveredDistrictRef.current = canonical;
            applyDistrictStyles(
              polySourceRef.current,
              borderSourceRef.current,
              selectedDistrictRef.current,
              canonical,
              viewer.clock.currentTime
            );
            viewer.scene.requestRender();
          }
          if (canonical) {
            setHoverInfo({ name: canonical, x: movement.endPosition.x, y: movement.endPosition.y });
          } else {
            setHoverInfo(null);
          }
        };
        viewer.screenSpaceEventHandler.setInputAction(moveHandler, ScreenSpaceEventType.MOUSE_MOVE);
        removeListeners.push(() => {
          if (!viewer.isDestroyed()) viewer.screenSpaceEventHandler.removeInputAction(ScreenSpaceEventType.MOUSE_MOVE);
        });

        const stopSpin = () => {
          if (!isFlightRunningRef.current && modeRef.current === "intro") {
            spinEnabledRef.current = false;
          }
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

        viewer.canvas.addEventListener("pointerdown", stopSpin);
        viewer.canvas.addEventListener("wheel", handleWheel, { passive: false });
        removeListeners.push(() => viewer.canvas.removeEventListener("pointerdown", stopSpin));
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
      modisLayerRef.current = null;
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

    GeoJsonDataSource.load(geoData, {
      clampToGround: false,
      stroke: Color.fromCssColorString("#75f4b4"),
      strokeWidth: 1.5,
      fill: Color.fromCssColorString("#30d9a0").withAlpha(0.045),
    }).then(polySource => {
      if (!active || viewer.isDestroyed()) {
        if (typeof polySource.destroy === "function" && !polySource.isDestroyed?.()) polySource.destroy();
        return;
      }

      if (prevPoly && viewer.dataSources.contains(prevPoly)) {
        viewer.dataSources.remove(prevPoly, true);
      }
      if (prevBorder && viewer.dataSources.contains(prevBorder)) {
        viewer.dataSources.remove(prevBorder, true);
      }

      const borderSource = new CustomDataSource("karnataka-district-borders");
      const features = geoData?.features || [];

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
                material: new ColorMaterialProperty(Color.fromCssColorString("#a2e2d2").withAlpha(0.68)),
              },
            });
            lineEntity._districtName = name;
            lineEntity._districtKey = key;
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
      applyDistrictStyles(polySource, borderSource, selectedDistrictRef.current, hoveredDistrictRef.current, viewer.clock.currentTime);
      viewer.scene.requestRender();
    }).catch(error => {
      console.error("Could not load Karnataka district boundaries into Cesium:", error);
    });

    return () => {
      active = false;
    };
  }, [geoData, viewerEpoch]);

  // Update active highlight whenever selectedDistrict changes.
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return;
    applyDistrictStyles(
      polySourceRef.current,
      borderSourceRef.current,
      selectedDistrict,
      hoveredDistrictRef.current,
      viewer.clock.currentTime
    );
    viewer.scene.requestRender();
  }, [selectedDistrict, viewerEpoch]);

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

  // Load base NASA Blue Marble Next Generation (or ArcGIS World Imagery if key is configured).
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;
    const imageryLayers = [];
    const removeListeners = [];
    const removeRenderConfirmations = new Set();
    const scheduledSources = new Set();
    const renderedSources = new Set();
    let active = true;
    setImageryStatus("loading");
    setImageryMessage("");

    try {
      const { provider, sourceName, urlForTile } = createBaseImageryProvider();
      const imageryLayer = viewer.imageryLayers.addImageryProvider(provider, 0);
      imageryLayer.show = true;
      imageryLayer.alpha = 1;
      imageryLayer.brightness = 1.08;
      imageryLayer.contrast = 1.06;
      imageryLayers.push(imageryLayer);

      const requestImage = provider.requestImage.bind(provider);
      provider.requestImage = (x, y, level, request) => {
        const result = requestImage(x, y, level, request);
        if (!result || typeof result.then !== "function") return result;
        return result.then(image => {
          if (active && image && !viewer.isDestroyed() && !renderedSources.has(sourceName) && !scheduledSources.has(sourceName)) {
            const url = urlForTile(x, y, level);
            scheduledSources.add(sourceName);
            const removeRender = viewer.scene.postRender.addEventListener(() => {
              removeRender?.();
              removeRenderConfirmations.delete(removeRender);
              scheduledSources.delete(sourceName);
              if (!active || viewer.isDestroyed()) return;
              renderedSources.add(sourceName);
              setImageryStatus("online");
              setImageryMessage("");
              console.info("Cesium imagery tile rendered", { sourceName, url, x, y, level });
            });
            removeRenderConfirmations.add(removeRender);
          }
          return image;
        });
      };

      const removeError = provider.errorEvent.addEventListener(error => {
        if (!active) return;
        console.warn("Cesium base imagery tile warning", { sourceName, error });
        if (!renderedSources.size) {
          setImageryStatus("unavailable");
          setImageryMessage(`${sourceName} tiles could not be loaded.`);
        }
      });
      removeListeners.push(removeError);
      viewer.scene.requestRender();
    } catch (error) {
      if (active) {
        setImageryStatus("unavailable");
        setImageryMessage(error?.message || "NASA satellite imagery could not be reached.");
      }
    }

    return () => {
      active = false;
      removeListeners.forEach(remove => remove?.());
      removeRenderConfirmations.forEach(remove => remove?.());
      removeRenderConfirmations.clear();
      imageryLayers.forEach(layer => {
        if (!viewer.isDestroyed()) viewer.imageryLayers.remove(layer, true);
      });
    };
  }, [attempt, imageryAttempt, viewerEpoch]);

  // Optional toggleable NASA GIBS Terra MODIS True Color daily overlay on the same globe.
  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;

    if (overlayLayer !== "modis") {
      if (modisLayerRef.current && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(modisLayerRef.current, true);
        modisLayerRef.current = null;
        viewer.scene.requestRender();
      }
      return undefined;
    }

    const controller = new AbortController();
    let active = true;
    let addedLayer = null;
    let removeError = null;
    setModisStatus({ state: "loading", date: "" });

    resolveGibsDate(controller.signal).then(date => {
      if (!active || viewer.isDestroyed()) return;
      const { provider } = createModisImageryProvider(date);
      addedLayer = viewer.imageryLayers.addImageryProvider(provider);
      addedLayer.alpha = 0.92;
      addedLayer.brightness = 1.05;
      modisLayerRef.current = addedLayer;
      removeError = provider.errorEvent.addEventListener(() => {
        // Silently degrade to Blue Marble base if individual MODIS tiles miss.
        if (active) setModisStatus({ state: "partial", date });
      });
      setModisStatus({ state: "online", date });
      viewer.scene.requestRender();
    }).catch(error => {
      if (error?.name === "AbortError" || !active) return;
      setModisStatus({ state: "unavailable", date: "" });
    });

    return () => {
      active = false;
      controller.abort();
      removeError?.();
      if (addedLayer && !viewer.isDestroyed()) {
        viewer.imageryLayers.remove(addedLayer, true);
        if (modisLayerRef.current === addedLayer) modisLayerRef.current = null;
        viewer.scene.requestRender();
      }
    };
  }, [overlayLayer, viewerEpoch]);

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

      {hoverInfo && mode === "dashboard" && (
        <div
          ref={hoverTooltipRef}
          className="cesium-hover-tooltip"
          style={{ left: hoverInfo.x + 14, top: hoverInfo.y - 12 }}
          aria-hidden="true"
        >
          <span>{hoverInfo.name}</span>
          <small>Click to inspect</small>
        </div>
      )}

      <div className="mission-copy">
        <p className="mission-kicker"><Radio size={15} /> AGRICULTURAL INTELLIGENCE · 01</p>
        <h1>See your land<br />in a <em>new light.</em></h1>
        <p className="mission-desc">
          From orbit to the field. Explore all 31 districts of Karnataka through real NASA Earth observations and district-scale insight.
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
          <strong>{arcgisToken ? "ARCGIS WORLD IMAGERY" : "NASA GIBS · BLUE MARBLE"}</strong>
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
                ? "NASA IMAGERY ONLINE"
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
