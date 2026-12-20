const GIBS_ROOT = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best";
const EOX_ROOT = "https://tiles.maps.eox.at/wmts/1.0.0";
const PC_STAC_SEARCH = "https://planetarycomputer.microsoft.com/api/stac/v1/search";
const PC_ITEM_TILES = "https://planetarycomputer.microsoft.com/api/data/v1/item/tiles/WebMercatorQuad";
const IMAGE_TYPE = "image/";

const DAILY_CACHE_KEY = "fieldshift-gibs-daily-v2";
const S2_SCENE_CACHE_PREFIX = "fieldshift-s2-scene-v1:";

// Camera altitude thresholds (meters) controlling progressive multi-resolution imagery.
export const ALTITUDE_THRESHOLDS = {
  regionalEnter: 2_800_000, // Activate Sentinel-2 10m mosaic below ~2,800 km
  regionalExit: 3_050_000,  // Hysteresis avoids flicker while scrolling at boundary
  districtEnter: 680_000,   // Activate high-res ArcGIS tier (if configured) below ~680 km
  districtExit: 760_000,
};

export function getImageryTier(heightMeters, currentTier = "global") {
  if (!Number.isFinite(heightMeters)) return currentTier;
  if (currentTier === "district") {
    if (heightMeters <= ALTITUDE_THRESHOLDS.districtExit) return "district";
    return heightMeters <= ALTITUDE_THRESHOLDS.regionalExit ? "regional" : "global";
  }
  if (currentTier === "regional") {
    if (heightMeters <= ALTITUDE_THRESHOLDS.districtEnter) return "district";
    if (heightMeters > ALTITUDE_THRESHOLDS.regionalExit) return "global";
    return "regional";
  }
  if (heightMeters <= ALTITUDE_THRESHOLDS.districtEnter) return "district";
  if (heightMeters <= ALTITUDE_THRESHOLDS.regionalEnter) return "regional";
  return "global";
}

export const IMAGERY_PROVIDERS = {
  bluemarble: {
    id: "bluemarble",
    name: "NASA GIBS Blue Marble Next Generation",
    shortName: "NASA Blue Marble",
    resolution: "~500 m native (levels 0–8)",
    observationDate: "Static seasonal composite",
    license: "NASA Earthdata Open Data (Public Domain)",
    credit: "NASA EOSDIS GIBS · Blue Marble Next Generation",
    minLevel: 0,
    maxLevel: 8,
  },
  s2cloudless2025: {
    id: "s2cloudless2025",
    name: "EOX Sentinel-2 Cloudless 2025",
    shortName: "Sentinel-2 Cloudless 2025",
    resolution: "~10 m native (levels 5–14)",
    observationDate: "2025 annual cloud-free composite",
    license: "CC BY-NC-SA 4.0 (commercial license required)",
    credit: "Sentinel-2 cloudless by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2025) · CC BY-NC-SA 4.0",
    minLevel: 5,
    maxLevel: 14,
  },
  s2cloudless2024: {
    id: "s2cloudless2024",
    name: "EOX Sentinel-2 Cloudless 2024",
    shortName: "Sentinel-2 Cloudless 2024",
    resolution: "~10 m native (levels 5–14)",
    observationDate: "2024 annual cloud-free composite",
    license: "CC BY-NC-SA 4.0 (commercial license required)",
    credit: "Sentinel-2 cloudless by EOX IT Services GmbH (Contains modified Copernicus Sentinel data 2024) · CC BY-NC-SA 4.0",
    minLevel: 5,
    maxLevel: 14,
  },
  arcgis: {
    id: "arcgis",
    name: "ArcGIS World Imagery",
    shortName: "ArcGIS World Imagery",
    resolution: "Sub-meter to 15 m variable (levels 7–18)",
    observationDate: "Multi-date basemap mosaic (varies by location)",
    license: "Esri ArcGIS Location Platform (metered key)",
    credit: "Esri, Maxar, Earthstar Geographics, and the GIS User Community",
    minLevel: 7,
    maxLevel: 18,
  },
  sentinel2Scene: {
    id: "sentinel2Scene",
    name: "Sentinel-2 L2A (Planetary Computer)",
    shortName: "Sentinel-2 L2A Scene",
    resolution: "10 m native (B04/B03/B02, levels 8–14)",
    observationDate: "Per-scene acquisition date",
    license: "Copernicus Sentinel Data Legal Notice · Microsoft Planetary Computer",
    credit: "Contains modified Copernicus Sentinel data · Microsoft Planetary Computer",
    minLevel: 8,
    maxLevel: 14,
  },
  viirsDaily: {
    id: "viirsDaily",
    name: "NASA GIBS VIIRS NOAA-20 True Color",
    shortName: "VIIRS NOAA-20 Daily",
    layerId: "VIIRS_NOAA20_CorrectedReflectance_TrueColor",
    resolution: "~375 m native daily swath (levels 0–9)",
    license: "NASA Earthdata Open Data (Public Domain)",
    credit: "NASA EOSDIS GIBS · NOAA-20 VIIRS Corrected Reflectance True Color",
    minLevel: 0,
    maxLevel: 9,
  },
  modisDaily: {
    id: "modisDaily",
    name: "NASA GIBS MODIS Terra True Color",
    shortName: "MODIS Terra Archive",
    layerId: "MODIS_Terra_CorrectedReflectance_TrueColor",
    resolution: "~250 m native daily swath (levels 0–9)",
    license: "NASA Earthdata Open Data (Public Domain)",
    credit: "NASA EOSDIS GIBS · Terra MODIS Corrected Reflectance True Color",
    minLevel: 0,
    maxLevel: 9,
  },
};

export const blueMarbleCredit = IMAGERY_PROVIDERS.bluemarble.credit;
export const gibsCredit = IMAGERY_PROVIDERS.modisDaily.credit;

export function blueMarbleTileUrl(z = "{z}", y = "{y}", x = "{x}") {
  return `${GIBS_ROOT}/BlueMarble_NextGeneration/default/GoogleMapsCompatible_Level8/${z}/${y}/${x}.jpeg`;
}

export function eoxSentinel2TileUrl(year = 2025, z = "{z}", y = "{y}", x = "{x}") {
  return `${EOX_ROOT}/s2cloudless-${year}_3857/default/GoogleMapsCompatible/${z}/${y}/${x}.jpg`;
}

export function arcgisWorldImageryTileUrl(token, z = "{z}", y = "{y}", x = "{x}") {
  return `https://ibasemaps-api.arcgis.com/arcgis/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}?token=${encodeURIComponent(token)}`;
}

export function gibsLayerTileUrl(layerId, date, z = "{z}", y = "{y}", x = "{x}") {
  return `${GIBS_ROOT}/${layerId}/default/${date}/GoogleMapsCompatible_Level9/${z}/${y}/${x}.jpg`;
}

export function gibsTileUrl(date, z = "{z}", y = "{y}", x = "{x}") {
  return gibsLayerTileUrl(IMAGERY_PROVIDERS.modisDaily.layerId, date, z, y, x);
}

// Planetary Computer TiTiler expects WebMercatorQuad/{z}/{x}/{y} (NOT {z}/{y}/{x}).
export function planetaryComputerSceneTileUrl(itemId) {
  const encodedItem = encodeURIComponent(itemId);
  return `${PC_ITEM_TILES}/{z}/{x}/{y}@1x.png?collection=sentinel-2-l2a&item=${encodedItem}&assets=visual&nodata=0`;
}

function extractHttpStatus(error) {
  const status = error?.statusCode ?? error?.response?.status;
  if (Number.isFinite(status)) return status;
  const match = String(error?.message || "").match(/\b(401|403|404|429|500|502|503|504)\b/);
  return match ? Number(match[1]) : null;
}

function isRetryableStatus(status) {
  return status == null || status === 429 || status === 500 || status === 502 || status === 503 || status === 504;
}

/**
 * Wraps a Cesium ImageryProvider's requestImage with:
 * - in-flight request deduplication (avoids duplicate fetches for the same tile)
 * - bounded retry with exponential backoff for transient errors (never retries 401/403/404)
 * - auth failure detection (401/403) for graceful fallback (e.g., ArcGIS key rejected)
 * - pending tile count + first-success render callbacks for UI status indicators
 */
export function enhanceProviderRequests(provider, {
  sourceId,
  maxRetries = 2,
  onPendingChange,
  onTileLoaded,
  onTileError,
  onAuthError,
} = {}) {
  const originalRequestImage = provider.requestImage.bind(provider);
  const inFlight = new Map();
  let authFailed = false;
  let consecutiveFailures = 0;

  const attemptFetch = (x, y, level, request, attemptIndex) => {
    let result;
    try {
      result = originalRequestImage(x, y, level, request);
    } catch (syncErr) {
      return Promise.reject(syncErr);
    }
    // Undefined means Cesium's RequestScheduler throttled this tile; never cache or retry it.
    if (!result || typeof result.then !== "function") {
      return result;
    }
    return result.then(
      image => {
        consecutiveFailures = 0;
        onTileLoaded?.({ sourceId, x, y, level, image });
        return image;
      },
      error => {
        const status = extractHttpStatus(error);
        if (status === 401 || status === 403) {
          if (!authFailed) {
            authFailed = true;
            onAuthError?.({ sourceId, status, error, x, y, level });
          }
          throw error;
        }
        if (attemptIndex < maxRetries && isRetryableStatus(status)) {
          const delayMs = 350 * Math.pow(3, attemptIndex);
          return new Promise(resolve => window.setTimeout(resolve, delayMs)).then(() =>
            attemptFetch(x, y, level, request, attemptIndex + 1)
          );
        }
        consecutiveFailures += 1;
        onTileError?.({ sourceId, status, error, x, y, level, consecutiveFailures });
        throw error;
      }
    );
  };

  provider.requestImage = (x, y, level, request) => {
    if (authFailed) return Promise.reject(new Error(`${sourceId} authorization rejected.`));
    const key = `${level}/${y}/${x}`;
    const existing = inFlight.get(key);
    if (existing) return existing;

    const result = attemptFetch(x, y, level, request, 0);
    if (!result || typeof result.then !== "function") return result;

    onPendingChange?.(1);
    const tracked = result.finally(() => {
      inFlight.delete(key);
      onPendingChange?.(-1);
    });
    inFlight.set(key, tracked);
    return tracked;
  };

  return provider;
}

async function gibsTileIsValid(layerId, date, signal) {
  const response = await fetch(gibsLayerTileUrl(layerId, date, 2, 1, 2), { mode: "cors", signal });
  if (!response.ok || !response.headers.get("content-type")?.toLowerCase().startsWith(IMAGE_TYPE)) return false;
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes.length <= 3 || bytes[0] !== 0xff || bytes[1] !== 0xd8) return false;
  if (typeof createImageBitmap !== "function") return bytes.length > 5000;

  let bitmap;
  try {
    bitmap = await createImageBitmap(new Blob([bytes], { type: "image/jpeg" }));
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const context = canvas.getContext("2d", { willReadFrequently: true });
    if (!context) return false;
    context.drawImage(bitmap, 0, 0);
    const pixels = context.getImageData(0, 0, bitmap.width, bitmap.height).data;
    let populated = 0;
    for (let index = 0; index < pixels.length; index += 4) {
      if (pixels[index] + pixels[index + 1] + pixels[index + 2] > 72) populated += 1;
    }
    return populated / (pixels.length / 4) > 0.04;
  } catch {
    return false;
  } finally {
    bitmap?.close?.();
  }
}

async function probeLayerDate(layerId, maxDaysBack, signal) {
  const today = new Date();
  const dates = Array.from({ length: maxDaysBack }, (_, daysAgo) => {
    const candidate = new Date(today);
    candidate.setUTCDate(candidate.getUTCDate() - 1 - daysAgo);
    return candidate.toISOString().slice(0, 10);
  });

  for (let index = 0; index < dates.length; index += 8) {
    const batch = dates.slice(index, index + 8);
    const results = await Promise.all(
      batch.map(async date => {
        try {
          return await gibsTileIsValid(layerId, date, signal) ? date : null;
        } catch (error) {
          if (error?.name === "AbortError") throw error;
          return null;
        }
      })
    );
    const found = results.find(Boolean);
    if (found) return found;
  }
  return null;
}

/**
 * Resolves the latest valid NASA GIBS daily true-color swath over India.
 * Prefers NOAA-20 VIIRS (active daily swath) and falls back to Terra MODIS archive if unavailable.
 */
export async function resolveGibsDailyLayer(signal) {
  try {
    const raw = window.sessionStorage.getItem(DAILY_CACHE_KEY);
    if (raw) {
      const cached = JSON.parse(raw);
      const todayKey = new Date().toISOString().slice(0, 10);
      if (cached?.checkedDay === todayKey && cached?.layerId && cached?.date) {
        if (await gibsTileIsValid(cached.layerId, cached.date, signal)) return cached;
      }
    }
  } catch (error) {
    if (error?.name === "AbortError") throw error;
  }

  const todayKey = new Date().toISOString().slice(0, 10);
  const viirsDate = await probeLayerDate(IMAGERY_PROVIDERS.viirsDaily.layerId, 30, signal);
  if (viirsDate) {
    const meta = {
      sourceKey: "viirsDaily",
      layerId: IMAGERY_PROVIDERS.viirsDaily.layerId,
      name: IMAGERY_PROVIDERS.viirsDaily.shortName,
      credit: IMAGERY_PROVIDERS.viirsDaily.credit,
      resolution: IMAGERY_PROVIDERS.viirsDaily.resolution,
      date: viirsDate,
      isArchive: false,
      checkedDay: todayKey,
    };
    try { window.sessionStorage.setItem(DAILY_CACHE_KEY, JSON.stringify(meta)); } catch { /* optional */ }
    return meta;
  }

  const modisDate = await probeLayerDate(IMAGERY_PROVIDERS.modisDaily.layerId, 46, signal);
  if (modisDate) {
    const meta = {
      sourceKey: "modisDaily",
      layerId: IMAGERY_PROVIDERS.modisDaily.layerId,
      name: IMAGERY_PROVIDERS.modisDaily.shortName,
      credit: IMAGERY_PROVIDERS.modisDaily.credit,
      resolution: IMAGERY_PROVIDERS.modisDaily.resolution,
      date: modisDate,
      isArchive: true,
      checkedDay: todayKey,
    };
    try { window.sessionStorage.setItem(DAILY_CACHE_KEY, JSON.stringify(meta)); } catch { /* optional */ }
    return meta;
  }

  throw new Error("NASA GIBS has no valid VIIRS or MODIS true-color swath available over South India.");
}

export async function resolveGibsDate(signal) {
  const meta = await resolveGibsDailyLayer(signal);
  return meta.date;
}

const sceneMemoryCache = new Map();

/**
 * Searches Microsoft Planetary Computer's public STAC API for the most recent
 * low-cloud Sentinel-2 L2A scene covering the requested bounding box.
 */
export async function findLatestSentinel2Scene(bounds, { maxCloudCover = 20, lookbackDays = 90, signal } = {}) {
  if (!bounds || !Number.isFinite(bounds.west) || !Number.isFinite(bounds.east)) {
    throw new Error("A valid district bounding box is required to search Sentinel-2 scenes.");
  }

  // Round bbox to 0.1 deg so repeated visits share the cached lookup.
  const rounded = [
    Math.floor(bounds.west * 10) / 10,
    Math.floor(bounds.south * 10) / 10,
    Math.ceil(bounds.east * 10) / 10,
    Math.ceil(bounds.north * 10) / 10,
  ];
  const dayKey = new Date().toISOString().slice(0, 10);
  const cacheKey = `${dayKey}:${rounded.join(",")}:${maxCloudCover}`;

  if (sceneMemoryCache.has(cacheKey)) {
    return sceneMemoryCache.get(cacheKey);
  }
  try {
    const stored = window.sessionStorage.getItem(`${S2_SCENE_CACHE_PREFIX}${cacheKey}`);
    if (stored) {
      const parsed = JSON.parse(stored);
      sceneMemoryCache.set(cacheKey, parsed);
      return parsed;
    }
  } catch { /* optional storage */ }

  const end = new Date();
  const start = new Date(end);
  start.setUTCDate(start.getUTCDate() - lookbackDays);

  const response = await fetch(PC_STAC_SEARCH, {
    method: "POST",
    mode: "cors",
    signal,
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify({
      collections: ["sentinel-2-l2a"],
      bbox: [bounds.west, bounds.south, bounds.east, bounds.north],
      datetime: `${start.toISOString().slice(0, 10)}T00:00:00Z/${end.toISOString().slice(0, 10)}T23:59:59Z`,
      query: { "eo:cloud_cover": { lt: maxCloudCover } },
      sortby: [{ field: "properties.datetime", direction: "desc" }],
      limit: 6,
    }),
  });

  if (!response.ok) {
    throw new Error(`Planetary Computer STAC returned HTTP ${response.status}.`);
  }
  const payload = await response.json();
  const features = Array.isArray(payload?.features) ? payload.features : [];
  if (!features.length) {
    return null;
  }

  // Prefer the newest scene; break same-day ties by lowest cloud cover.
  const best = features
    .filter(item => item?.id && Array.isArray(item.bbox) && item.bbox.length >= 4 && item?.properties?.datetime)
    .sort((a, b) => {
      const dateA = a.properties.datetime.slice(0, 10);
      const dateB = b.properties.datetime.slice(0, 10);
      if (dateA !== dateB) return dateB.localeCompare(dateA);
      return (a.properties["eo:cloud_cover"] ?? 100) - (b.properties["eo:cloud_cover"] ?? 100);
    })[0];

  if (!best) return null;

  const scene = {
    id: best.id,
    datetime: best.properties.datetime,
    date: best.properties.datetime.slice(0, 10),
    cloudCover: Number.isFinite(best.properties["eo:cloud_cover"])
      ? Number(best.properties["eo:cloud_cover"].toFixed(1))
      : null,
    platform: String(best.properties.platform || "Sentinel-2").toUpperCase(),
    bbox: best.bbox.slice(0, 4),
    resolution: "10 m native",
    tileUrlTemplate: planetaryComputerSceneTileUrl(best.id),
    credit: IMAGERY_PROVIDERS.sentinel2Scene.credit,
  };

  sceneMemoryCache.set(cacheKey, scene);
  try {
    window.sessionStorage.setItem(`${S2_SCENE_CACHE_PREFIX}${cacheKey}`, JSON.stringify(scene));
  } catch { /* optional storage */ }
  return scene;
}
