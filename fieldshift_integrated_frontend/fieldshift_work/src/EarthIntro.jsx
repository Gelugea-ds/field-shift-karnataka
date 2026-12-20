import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import { ArrowDown, LoaderCircle, Radio, RotateCcw } from "lucide-react";
import {
  Cartesian3,
  Color,
  EasingFunction,
  EllipsoidTerrainProvider,
  GeoJsonDataSource,
  Math as CesiumMath,
  ColorMaterialProperty,
  WebMercatorTilingScheme,
  ScreenSpaceEventType,
  UrlTemplateImageryProvider,
  Viewer,
} from "cesium";
import { blueMarbleCredit, blueMarbleTileUrl } from "./imagery";

const arcgisToken = import.meta.env.VITE_ARCGIS_API_KEY;
const smoothCameraEasing = typeof EasingFunction?.CUBIC_IN_OUT === "function"
  ? EasingFunction.CUBIC_IN_OUT
  : value => value * value * (3 - 2 * value);

function createEarthImageryProvider() {
  if (arcgisToken) {
    return new UrlTemplateImageryProvider({
      url: `https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}?token=${encodeURIComponent(arcgisToken)}`,
      tilingScheme: new WebMercatorTilingScheme(),
      maximumLevel: 19,
      credit: "Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    });
  }
  return new UrlTemplateImageryProvider({
    url: blueMarbleTileUrl(),
    tilingScheme: new WebMercatorTilingScheme(),
    minimumLevel: 0,
    maximumLevel: 8,
    hasAlphaChannel: false,
    credit: blueMarbleCredit,
  });
}

function propertyValue(entity, time) {
  try { return entity?.properties?.getValue?.(time) || {}; }
  catch { return {}; }
}

function propertyDistrictName(entity, time) {
  const properties = propertyValue(entity, time);
  for (const key of ["DISTRICT", "District", "district", "dtname", "DTNAME", "NAME_2", "name", "NAME", "district_n"]) {
    if (properties[key]) return String(properties[key]);
  }
  return entity?.name || "";
}

const normalizeDistrict = value => String(value || "").toLowerCase().replace(/[^a-z]/g, "");

function findDistrictTarget(collection, districtName) {
  const wanted = normalizeDistrict(districtName);
  const feature = collection?.features?.find(item => {
    const properties = item.properties || {};
    const name = ["DISTRICT", "District", "district", "dtname", "DTNAME", "NAME_2", "name", "NAME", "district_n"].find(key => properties[key]);
    return normalizeDistrict(name ? properties[name] : "") === wanted;
  });
  if (!feature) return null;
  const coordinates = [];
  const visit = value => {
    if (!Array.isArray(value)) return;
    if (value.length >= 2 && Number.isFinite(value[0]) && Number.isFinite(value[1])) coordinates.push([value[0], value[1]]);
    else value.forEach(visit);
  };
  visit(feature.geometry?.coordinates);
  if (!coordinates.length) return null;
  const lons = coordinates.map(point => point[0]);
  const lats = coordinates.map(point => point[1]);
  const west = Math.min(...lons); const east = Math.max(...lons);
  const south = Math.min(...lats); const north = Math.max(...lats);
  const span = Math.max(east - west, north - south);
  return { longitude: (west + east) / 2, latitude: (south + north) / 2, height: Math.max(280000, Math.min(850000, span * 155000)) };
}

function styleDistricts(source, selectedName, time) {
  const selected = normalizeDistrict(selectedName);
  source.entities.values.forEach(entity => {
    if (!entity.polygon) return;
    const active = normalizeDistrict(propertyDistrictName(entity, time)) === selected;
    entity.polygon.material = new ColorMaterialProperty(Color.fromCssColorString(active ? "#19e6a0" : "#8bcfc2").withAlpha(active ? 0.19 : 0.025));
    entity.polygon.outline = true;
    entity.polygon.outlineColor = Color.fromCssColorString(active ? "#42ffc1" : "#b2e8da").withAlpha(active ? 0.98 : 0.72);
    entity.polygon.outlineWidth = active ? 3.2 : 1.35;
  });
}

const EarthIntro = forwardRef(function EarthIntro({ onComplete, mode = "intro", selectedDistrict, onDistrictSelect, onImageryStatus, replayKey = 0, reducedMotion, geoData }, ref) {
  const globeRef = useRef(null);
  const viewerRef = useRef(null);
  const startFlightRef = useRef(null);
  const resetCameraRef = useRef(null);
  const replayCameraRef = useRef(null);
  const boundarySourceRef = useRef(null);
  const onCompleteRef = useRef(onComplete);
  const districtSelectRef = useRef(onDistrictSelect);
  const selectedDistrictRef = useRef(selectedDistrict);
  const previousSelectedRef = useRef(selectedDistrict);
  const modeRef = useRef(mode);
  const dataRef = useRef(geoData);
  const [phase, setPhase] = useState("ORBITAL SURVEY");
  const [imageryStatus, setImageryStatus] = useState("loading");
  const [imageryMessage, setImageryMessage] = useState("");
  const [failure, setFailure] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [imageryAttempt, setImageryAttempt] = useState(0);
  const [viewerEpoch, setViewerEpoch] = useState(0);

  useEffect(() => { dataRef.current = geoData; }, [geoData]);
  useEffect(() => { onCompleteRef.current = onComplete; }, [onComplete]);
  useEffect(() => { districtSelectRef.current = onDistrictSelect; }, [onDistrictSelect]);
  useEffect(() => { modeRef.current = mode; }, [mode]);
  useEffect(() => { onImageryStatus?.(imageryStatus); }, [imageryStatus, onImageryStatus]);
  useImperativeHandle(ref, () => ({
    startKarnatakaFlight: options => startFlightRef.current?.(options),
    resetToKarnataka: () => resetCameraRef.current?.(),
  }), []);

  useEffect(() => {
    if (failure) return undefined;
    let active = true;
    let viewer = null;
    let flightStarted = false;
    let spinEnabled = !reducedMotion;
    let boundaryRevealStarted = false;
    const timers = new Set();
    const removeListeners = [];
    let boundarySource = null;
    let inKarnataka = modeRef.current === "dashboard";
    if (inKarnataka) spinEnabled = false;
    let boundaryPromiseResolve;
    let boundaryPromiseReject;
    const boundaryPromise = new Promise((resolve, reject) => {
      boundaryPromiseResolve = resolve;
      boundaryPromiseReject = reject;
    });
    const schedule = (callback, delay) => {
      const id = window.setTimeout(() => {
        timers.delete(id);
        if (active) callback();
      }, delay);
      timers.add(id);
      return id;
    };
    const fail = (error) => {
      if (!active) return;
      console.error("Field Shift Earth intro failed.", error);
      setFailure(error?.message || "The Earth scene could not be initialized.");
    };
    let boundaryAttempts = 0;
    const loadBoundaries = () => {
      if (!active || boundarySource) return;
      const collection = dataRef.current;
      if (!collection) {
        boundaryAttempts += 1;
        if (boundaryAttempts > 60) {
          boundaryPromiseReject(new Error("Karnataka district boundaries did not arrive from the backend."));
          return;
        }
        schedule(loadBoundaries, 250);
        return;
      }
      GeoJsonDataSource.load(collection, {
        clampToGround: false,
        stroke: Color.fromCssColorString("#75f4b4"),
        strokeWidth: 2.4,
        fill: Color.fromCssColorString("#30d9a0").withAlpha(0.035),
      }).then((source) => {
        if (!active || viewer?.isDestroyed()) {
          if (typeof source.destroy === "function" && !source.isDestroyed?.()) source.destroy();
          return;
        }
        boundarySource = source;
        boundarySourceRef.current = source;
        source.show = inKarnataka;
        viewer.dataSources.add(source);
        styleDistricts(source, selectedDistrictRef.current, viewer.clock.currentTime);
        boundaryPromiseResolve(source);
      }).catch(boundaryPromiseReject);
    };

    const initializeViewer = () => {
      if (!active) return;
      try {
      if (viewerRef.current && !viewerRef.current.isDestroyed()) {
        throw new Error("An Earth viewer is already active. Retry after the previous scene has closed.");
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
      setViewerEpoch(value => value + 1);
      viewer.resolutionScale = Math.min(window.devicePixelRatio || 1, 1.25);
      viewer.scene.backgroundColor = Color.fromCssColorString("#030812");
      viewer.scene.globe.enableLighting = true;
      viewer.scene.globe.baseColor = Color.fromCssColorString("#07121b");
      viewer.scene.globe.maximumScreenSpaceError = 2.5;
      viewer.scene.globe.showGroundAtmosphere = true;
      viewer.scene.fog.enabled = true;
      const cameraController = viewer.scene.screenSpaceCameraController;
      cameraController.enableInputs = true;
      cameraController.enableRotate = true;
      cameraController.enableTilt = true;
      cameraController.enableLook = true;
      cameraController.enableZoom = false;

      const renderListener = viewer.scene.renderError.addEventListener((_scene, error) => fail(error));
      removeListeners.push(renderListener);
      const contextLostListener = event => {
        console.error("Field Shift Cesium WebGL context lost", {
          webglVersion: viewer?.scene?.context?.webgl2 ? 2 : 1,
          resolutionScale: viewer?.resolutionScale,
          statusMessage: event?.statusMessage || "No browser status message",
        });
        fail(new Error("The browser lost the Cesium WebGL context. Reload the Earth scene to recover."));
      };
      viewer.canvas.addEventListener("webglcontextlost", contextLostListener);
      removeListeners.push(() => viewer?.canvas?.removeEventListener("webglcontextlost", contextLostListener));
      const spinListener = viewer.scene.preRender.addEventListener(() => {
        if (active && spinEnabled && !flightStarted) {
          viewer.camera.rotate(Cartesian3.UNIT_Z, 0.000035);
          viewer.scene.requestRender();
        }
      });
      removeListeners.push(spinListener);
      loadBoundaries();

      const completeIntro = () => {
        if (!active || boundaryRevealStarted) return;
        boundaryRevealStarted = true;
        cameraController.enableInputs = true;
        setPhase("KARNATAKA · DISTRICTS IN VIEW");
        inKarnataka = true;
        boundaryPromise.then(source => {
          if (!active) return;
          source.show = true;
          const entities = source.entities.values;
          entities.forEach(entity => { entity.show = false; });
          const interval = reducedMotion ? 4 : 24;
          entities.forEach((entity, index) => schedule(() => { entity.show = true; }, index * interval));
          schedule(() => {
            if (!active) return;
            flightStarted = false;
            onCompleteRef.current?.();
          }, entities.length * interval + (reducedMotion ? 20 : 420));
        }).catch(fail);
      };
      const flyToKarnataka = (fast = false) => {
        if (!active || !flightStarted || viewer.isDestroyed()) return;
        setPhase("KARNATAKA · DISTRICT APPROACH");
        cameraController.enableInputs = false;
        try {
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(76.7, 15.1, 2050000),
            duration: reducedMotion ? 0 : (fast ? 1.7 : 3.8),
            orientation: { heading: CesiumMath.toRadians(-3), pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: completeIntro,
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                cameraController.enableInputs = true;
                flightStarted = false;
                setPhase("ORBITAL SURVEY");
              }
            },
          });
        } catch (error) {
          cameraController.enableInputs = true;
          fail(error);
        }
      };
      const startDestinationFlight = ({ fast = false } = {}) => {
        if (!active || viewer.isDestroyed()) return false;
        if (flightStarted) return "running";
        flightStarted = true;
        spinEnabled = false;
        const departure = {
          position: Cartesian3.clone(viewer.camera.positionWC),
          direction: Cartesian3.clone(viewer.camera.directionWC),
          up: Cartesian3.clone(viewer.camera.upWC),
        };
        console.info("Field Shift Karnataka destination flight started from the user’s current globe view", departure);
        cameraController.enableInputs = false;
        setPhase("INDIA · ORBITAL APPROACH");
        try {
          viewer.camera.flyTo({
            destination: Cartesian3.fromDegrees(77.8, 19.5, 12200000),
            duration: reducedMotion ? 0 : (fast ? 1.5 : 3.1),
            orientation: { heading: CesiumMath.toRadians(-5), pitch: CesiumMath.toRadians(-62), roll: 0 },
            easingFunction: smoothCameraEasing,
            complete: () => queueMicrotask(() => { if (active) flyToKarnataka(fast); }),
            cancel: () => {
              if (active && !viewer.isDestroyed()) {
                cameraController.enableInputs = true;
                flightStarted = false;
                setPhase("ORBITAL SURVEY");
              }
            },
          });
          return true;
        } catch (error) {
          flightStarted = false;
          cameraController.enableInputs = true;
          fail(error);
          return false;
        }
      };

      startFlightRef.current = startDestinationFlight;
      resetCameraRef.current = () => {
        if (!active || viewer.isDestroyed() || flightStarted) return;
        cameraController.enableInputs = false;
        viewer.camera.cancelFlight();
        viewer.camera.flyTo({
          destination: Cartesian3.fromDegrees(76.7, 15.1, 2050000),
          duration: reducedMotion ? 0 : 1.5,
          orientation: { heading: CesiumMath.toRadians(-3), pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
          easingFunction: smoothCameraEasing,
          complete: () => { if (active && !viewer.isDestroyed()) cameraController.enableInputs = true; },
          cancel: () => { if (active && !viewer.isDestroyed()) cameraController.enableInputs = true; },
        });
      };
      replayCameraRef.current = () => {
        if (!active || viewer.isDestroyed()) return;
        viewer.camera.cancelFlight();
        flightStarted = true;
        boundaryRevealStarted = false;
        inKarnataka = false;
        spinEnabled = false;
        if (boundarySource) boundarySource.show = false;
        cameraController.enableInputs = false;
        viewer.camera.flyTo({
          destination: Cartesian3.fromDegrees(8, 19, 28500000),
          duration: reducedMotion ? 0 : 2.4,
          orientation: { heading: 0, pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
          easingFunction: smoothCameraEasing,
          complete: () => {
            if (!active || viewer.isDestroyed()) return;
            flightStarted = false;
            spinEnabled = !reducedMotion;
            cameraController.enableInputs = true;
            setPhase("ORBITAL SURVEY");
          },
          cancel: () => {
            if (!active || viewer.isDestroyed()) return;
            flightStarted = false;
            cameraController.enableInputs = true;
          },
        });
      };
      const clickHandler = movement => {
        if (!active || modeRef.current === "intro" || viewer.isDestroyed()) return;
        const picked = viewer.scene.pick(movement.position);
        const entity = picked?.id;
        if (!entity || !boundarySource?.entities?.contains(entity)) return;
        const name = propertyDistrictName(entity, viewer.clock.currentTime);
        if (name) districtSelectRef.current?.(name);
      };
      viewer.screenSpaceEventHandler.setInputAction(clickHandler, ScreenSpaceEventType.LEFT_CLICK);
      removeListeners.push(() => {
        if (!viewer.isDestroyed()) viewer.screenSpaceEventHandler.removeInputAction(ScreenSpaceEventType.LEFT_CLICK);
      });
      const stopSpin = () => { if (!flightStarted) spinEnabled = false; };
      const handleWheel = event => {
        event.preventDefault();
        if (flightStarted || modeRef.current !== "intro") return;
        wheelIntent += Math.min(Math.abs(event.deltaY), 180);
        window.clearTimeout(wheelTimer);
        wheelTimer = window.setTimeout(() => { wheelIntent = 0; }, 650);
        if (wheelIntent >= 340) startDestinationFlight();
      };
      let wheelIntent = 0;
      let wheelTimer = null;
      viewer.camera.setView({ destination: inKarnataka
        ? Cartesian3.fromDegrees(76.7, 15.1, 2050000)
        : Cartesian3.fromDegrees(8, 19, 28500000) });
      viewer.canvas.addEventListener("pointerdown", stopSpin);
      viewer.canvas.addEventListener("wheel", handleWheel, { passive: false });
      removeListeners.push(() => viewer.canvas.removeEventListener("pointerdown", stopSpin));
      removeListeners.push(() => viewer.canvas.removeEventListener("wheel", handleWheel));
      removeListeners.push(() => window.clearTimeout(wheelTimer));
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
      removeListeners.forEach(remove => remove?.());
      if (viewer && typeof viewer.isDestroyed === "function" && !viewer.isDestroyed()) {
        viewer.camera.cancelFlight();
        if (viewerRef.current === viewer) viewerRef.current = null;
        viewer.destroy();
      }
      boundarySourceRef.current = null;
    };
  }, [attempt, failure, reducedMotion]);

  useEffect(() => {
    const viewer = viewerRef.current;
    const source = boundarySourceRef.current;
    if (!viewer || viewer.isDestroyed() || !source) return;
    styleDistricts(source, selectedDistrict, viewer.clock.currentTime);
    viewer.scene.requestRender();
  }, [selectedDistrict, viewerEpoch]);

  useEffect(() => {
    const previous = previousSelectedRef.current;
    previousSelectedRef.current = selectedDistrict;
    const viewer = viewerRef.current;
    if (mode === "intro" || !viewer || viewer.isDestroyed() || previous === selectedDistrict) return;
    const target = findDistrictTarget(dataRef.current, selectedDistrict);
    if (!target) return;
    const controller = viewer.scene.screenSpaceCameraController;
    viewer.camera.cancelFlight();
    controller.enableInputs = false;
    viewer.camera.flyTo({
      destination: Cartesian3.fromDegrees(target.longitude, target.latitude, target.height),
      duration: reducedMotion ? 0 : 1.25,
      orientation: { heading: CesiumMath.toRadians(-3), pitch: -CesiumMath.PI_OVER_TWO, roll: 0 },
      easingFunction: smoothCameraEasing,
      complete: () => { if (viewerRef.current === viewer && !viewer.isDestroyed()) controller.enableInputs = true; },
      cancel: () => { if (viewerRef.current === viewer && !viewer.isDestroyed()) controller.enableInputs = true; },
    });
  }, [selectedDistrict, mode, reducedMotion]);

  useEffect(() => {
    if (!replayKey) return;
    replayCameraRef.current?.();
  }, [replayKey]);

  useEffect(() => {
    const viewer = viewerRef.current;
    if (!viewer || viewer.isDestroyed()) return undefined;
    const controller = new AbortController();
    const imageryLayers = [];
    const removeListeners = [];
    const removeRenderConfirmations = new Set();
    const scheduledSources = new Set();
    const renderedSources = new Set();
    let active = true;
    setImageryStatus("loading");
    setImageryMessage("");

    const addProvider = (provider, sourceName, urlForTile) => {
      const imageryLayer = viewer.imageryLayers.addImageryProvider(provider);
      imageryLayer.show = true;
      imageryLayer.alpha = 1;
      imageryLayer.brightness = 1;
      imageryLayers.push(imageryLayer);

      const requestImage = provider.requestImage.bind(provider);
      provider.requestImage = (x, y, level, request) => {
        const result = requestImage(x, y, level, request);
        if (!result || typeof result.then !== "function") return result;
        return result.then(image => {
          if (active && image && !viewer.isDestroyed() && !renderedSources.has(sourceName) && !scheduledSources.has(sourceName)) {
            const url = urlForTile(x, y, level);
            scheduledSources.add(sourceName);
            let removeRender;
            removeRender = viewer.scene.postRender.addEventListener(() => {
              removeRender?.();
              removeRenderConfirmations.delete(removeRender);
              scheduledSources.delete(sourceName);
              if (!active || viewer.isDestroyed()) return;
              renderedSources.add(sourceName);
              setImageryStatus("online");
              setImageryMessage("");
              console.info("Cesium imagery tile loaded and reached postRender", { sourceName, url, x, y, level });
            });
            removeRenderConfirmations.add(removeRender);
          }
          return image;
        });
      };

      const removeError = provider.errorEvent.addEventListener(error => {
        if (!active) return;
        console.error("Cesium imagery tile request failed", { sourceName, error });
        if (!renderedSources.size) {
          setImageryStatus("unavailable");
          setImageryMessage(`${sourceName} tiles could not be loaded.`);
        }
      });
      removeListeners.push(removeError);
      console.info("Field Shift imagery provider added to Cesium viewer", {
        provider: sourceName,
        layerCount: viewer.imageryLayers.length,
      });
    };

    const addImagery = () => {
      try {
        addProvider(createEarthImageryProvider(), arcgisToken ? "ArcGIS World Imagery" : "NASA GIBS Blue Marble Next Generation",
          (x, y, level) => arcgisToken
            ? `ArcGIS tile z=${level}, y=${y}, x=${x}`
            : blueMarbleTileUrl(level, y, x));
      } catch (error) {
        if (!active) return;
        if (!renderedSources.size) setImageryStatus("unavailable");
        setImageryMessage(error?.message || "NASA satellite imagery could not be reached.");
      }
    };
    addImagery();
    return () => {
      active = false;
      controller.abort();
      removeListeners.forEach(remove => remove?.());
      removeRenderConfirmations.forEach(remove => remove?.());
      removeRenderConfirmations.clear();
      imageryLayers.forEach(layer => {
        if (!viewer.isDestroyed()) viewer.imageryLayers.remove(layer, true);
      });
    };
  }, [attempt, failure, imageryAttempt, viewerEpoch]);

  const retry = () => {
    setFailure("");
    setImageryStatus("loading");
    setPhase("ORBITAL SURVEY");
    setAttempt(value => value + 1);
  };

  return (
    <main className={`earth-intro earth-mode-${mode}`} aria-label="Field Shift Earth mission scene">
      <div className="earth-globe" ref={globeRef} />
      <div className="earth-vignette" aria-hidden="true" />
      <div className="mission-copy">
        <p className="mission-kicker"><Radio size={15}/> AGRICULTURAL INTELLIGENCE · 01</p>
        <h1>See your land<br/>in a <em>new light.</em></h1>
        <p className="mission-desc">From orbit to the field. Explore Karnataka through Earth observation and district-scale insight.</p>
        <div className="mission-phase"><span className="phase-dot"/><span>{failure ? "SCENE INITIALIZATION FAILED" : phase}</span><span className="phase-rule"/></div>
        {failure ? (
          <div className="mission-error" role="alert">
            <p>{failure}</p>
            <div><button className="mission-enter" onClick={retry}><RotateCcw size={15}/> Retry Earth scene</button><button className="mission-skip" onClick={onComplete}>Continue to dashboard</button></div>
          </div>
        ) : <>
          <p className="mission-control-hint">Drag to explore · scroll over Earth to begin the Karnataka approach</p>
          <button className="mission-enter" disabled={phase !== "ORBITAL SURVEY"} onClick={() => startFlightRef.current?.()}>Enter Field Shift <ArrowDown size={17}/></button>
        </>}
      </div>
      <div className="mission-coordinates"><span>15° 19′ N</span><span>76° 28′ E</span><span>EARTH · 3D</span></div>
      <div className="mission-bottom">
        <div className="mission-telemetry"><span>DATA STREAM</span><strong>{arcgisToken ? "ARCGIS WORLD IMAGERY" : "NASA GIBS · BLUE MARBLE"}</strong></div>
        <div title={imageryMessage} className={`mission-loading ${imageryStatus === "unavailable" ? "imagery-warning" : ""}`}>{imageryStatus === "loading" && <LoaderCircle className="loading-spin" size={14}/ >}{failure ? "RETRY OR CONTINUE" : imageryStatus === "loading" ? "IMAGERY LOADING · FLIGHT CONTINUES" : imageryStatus === "online" ? "IMAGERY ONLINE" : "IMAGERY UNAVAILABLE · EARTH FLIGHT CONTINUES"}</div>
        {imageryStatus === "unavailable" && <button className="mission-skip" onClick={() => setImageryAttempt(value => value + 1)}>Retry imagery</button>}
      </div>
    </main>
  );
});

export default EarthIntro;
