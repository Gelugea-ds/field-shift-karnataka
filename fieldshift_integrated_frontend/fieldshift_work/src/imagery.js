const GIBS_BASE = "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/MODIS_Terra_CorrectedReflectance_TrueColor/default";
const IMAGE_TYPE = "image/";
const DATE_CACHE_KEY = "fieldshift-gibs-modis-date";

export const gibsCredit = "NASA EOSDIS GIBS · Terra MODIS Corrected Reflectance True Color";
export const blueMarbleCredit = "NASA EOSDIS GIBS · Blue Marble Next Generation";

export function gibsTileUrl(date, z = "{z}", y = "{y}", x = "{x}") {
  return `${GIBS_BASE}/${date}/GoogleMapsCompatible_Level9/${z}/${y}/${x}.jpg`;
}

export function blueMarbleTileUrl(z = "{z}", y = "{y}", x = "{x}") {
  return `https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/BlueMarble_NextGeneration/default/GoogleMapsCompatible_Level8/${z}/${y}/${x}.jpeg`;
}

async function tileIsImage(date, signal) {
  // A tile around India confirms that this date has usable imagery in the
  // region the app is about to show, without tying Viewer initialization to it.
  const response = await fetch(gibsTileUrl(date, 2, 1, 2), { mode: "cors", signal });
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

export async function resolveGibsDate(signal) {
  try {
    const cachedDate = window.sessionStorage.getItem(DATE_CACHE_KEY);
    if (cachedDate && await tileIsImage(cachedDate, signal)) return cachedDate;
  } catch (error) {
    if (error?.name === "AbortError") throw error;
  }

  const today = new Date();
  const dates = Array.from({ length: 46 }, (_, daysAgo) => {
    const candidate = new Date(today);
    candidate.setUTCDate(candidate.getUTCDate() - 1 - daysAgo);
    return candidate.toISOString().slice(0, 10);
  });

  // Probe in descending-date batches. This avoids dozens of serial 404s while
  // still choosing the freshest date that returns an actual JPEG.
  for (let index = 0; index < dates.length; index += 8) {
    const batch = dates.slice(index, index + 8);
    const results = await Promise.all(batch.map(async date => {
      try { return await tileIsImage(date, signal) ? date : null; }
      catch (error) {
        if (error?.name === "AbortError") throw error;
        return null;
      }
    }));
    const found = results.find(Boolean);
    if (found) {
      try { window.sessionStorage.setItem(DATE_CACHE_KEY, found); } catch { /* storage is optional */ }
      return found;
    }
  }
  throw new Error("NASA GIBS has no valid MODIS tile available for the last 46 days.");
}
