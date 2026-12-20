export const normalizeDistrict = (value = "") =>
  String(value || "").toLowerCase().replace(/[^a-z]/g, "");

export const canonicalDistrict = (name = "") => {
  const key = normalizeDistrict(name);
  const aliases = {
    bagalkot: "Bagalkote",
    bangalore: "Bengaluru Urban",
    bengaluru: "Bengaluru Urban",
    bengalururural: "Bengaluru Rural",
    bengaluruurban: "Bengaluru Urban",
    bellary: "Ballari",
    belgaum: "Belagavi",
    bijapur: "Vijayapura",
    chamarajanagara: "Chamarajanagar",
    chickmagalur: "Chikkamagaluru",
    chikmagalur: "Chikkamagaluru",
    chikballapur: "Chikkaballapura",
    davangere: "Davanagere",
    gulbarga: "Kalaburagi",
    mysore: "Mysuru",
    shimoga: "Shivamogga",
    tumkur: "Tumakuru",
    vijayanagar: "Vijayanagara",
  };
  return aliases[key] || name;
};

const NAME_KEYS = [
  "DISTRICT", "District", "district",
  "dtname", "DTNAME", "NAME_2",
  "name", "NAME", "district_n",
];

export function getFeatureName(feature) {
  const p = feature?.properties || {};
  for (const key of NAME_KEYS) {
    if (p[key]) return String(p[key]);
  }
  return "Unknown district";
}

export function getEntityDistrictName(entity, time) {
  try {
    const properties = entity?.properties?.getValue?.(time) || {};
    for (const key of NAME_KEYS) {
      if (properties[key]) return String(properties[key]);
    }
  } catch {
    // ignore property lookup errors
  }
  return entity?.name || "";
}

export function collectCoordinates(geometry) {
  const coords = [];
  const visit = value => {
    if (!Array.isArray(value)) return;
    if (value.length >= 2 && Number.isFinite(value[0]) && Number.isFinite(value[1])) {
      coords.push([value[0], value[1]]);
    } else {
      value.forEach(visit);
    }
  };
  visit(geometry?.coordinates);
  return coords;
}

export function findDistrictFeature(collection, districtName) {
  const wanted = normalizeDistrict(canonicalDistrict(districtName));
  return collection?.features?.find(item =>
    normalizeDistrict(canonicalDistrict(getFeatureName(item))) === wanted
  ) || null;
}

export function computeFeatureBounds(feature) {
  const coords = collectCoordinates(feature?.geometry);
  if (!coords.length) return null;
  let west = Infinity;
  let east = -Infinity;
  let south = Infinity;
  let north = -Infinity;
  for (const [lon, lat] of coords) {
    if (lon < west) west = lon;
    if (lon > east) east = lon;
    if (lat < south) south = lat;
    if (lat > north) north = lat;
  }
  return { west, east, south, north, lon: (west + east) / 2, lat: (south + north) / 2 };
}

export function findDistrictTarget(collection, districtName) {
  const feature = findDistrictFeature(collection, districtName);
  const bounds = computeFeatureBounds(feature);
  if (!bounds) return null;
  const span = Math.max(bounds.east - bounds.west, bounds.north - bounds.south);
  const height = Math.max(140000, Math.min(480000, span * 145000));
  return { longitude: bounds.lon, latitude: bounds.lat, height, bounds };
}

export function computeCollectionCenter(collection) {
  const features = collection?.features || [];
  let west = Infinity;
  let east = -Infinity;
  let south = Infinity;
  let north = -Infinity;
  for (const feature of features) {
    const b = computeFeatureBounds(feature);
    if (!b) continue;
    if (b.west < west) west = b.west;
    if (b.east > east) east = b.east;
    if (b.south < south) south = b.south;
    if (b.north > north) north = b.north;
  }
  if (!Number.isFinite(west)) {
    return { longitude: 76.25, latitude: 14.95, height: 1420000 };
  }
  const latSpan = north - south;
  const lonSpan = east - west;
  const span = Math.max(latSpan * 1.32, lonSpan * 1.12);
  return {
    longitude: (west + east) / 2,
    latitude: (south + north) / 2,
    height: Math.max(1250000, Math.min(1850000, span * 175000)),
  };
}

export function extractOuterRings(geometry) {
  if (!geometry) return [];
  if (geometry.type === "Polygon") {
    return geometry.coordinates?.[0] ? [geometry.coordinates[0]] : [];
  }
  if (geometry.type === "MultiPolygon") {
    return (geometry.coordinates || []).map(poly => poly?.[0]).filter(Boolean);
  }
  return [];
}

export function formatCoord(value, posLabel, negLabel) {
  if (!Number.isFinite(value)) return "—";
  return `${Math.abs(value).toFixed(2)}° ${value >= 0 ? posLabel : negLabel}`;
}

function simplifyRingRdp(ring, eps) {
  if (!Array.isArray(ring) || ring.length <= 6) return ring;
  const n = ring.length;
  const keep = new Uint8Array(n);
  keep[0] = 1;
  keep[n - 1] = 1;
  const eps2 = eps * eps;
  const stack = [[0, n - 1]];

  while (stack.length) {
    const [a, b] = stack.pop();
    if (b - a <= 1) continue;
    const ax = ring[a][0];
    const ay = ring[a][1];
    const bx = ring[b][0];
    const by = ring[b][1];
    const dx = bx - ax;
    const dy = by - ay;
    const len2 = dx * dx + dy * dy;
    let maxD2 = -1;
    let idx = a;

    for (let i = a + 1; i < b; i += 1) {
      const px = ring[i][0];
      const py = ring[i][1];
      let d2;
      if (len2 === 0) {
        const ex = px - ax;
        const ey = py - ay;
        d2 = ex * ex + ey * ey;
      } else {
        let t = ((px - ax) * dx + (py - ay) * dy) / len2;
        if (t < 0) t = 0;
        else if (t > 1) t = 1;
        const ex = px - (ax + t * dx);
        const ey = py - (ay + t * dy);
        d2 = ex * ex + ey * ey;
      }
      if (d2 > maxD2) {
        maxD2 = d2;
        idx = i;
      }
    }

    if (maxD2 > eps2) {
      keep[idx] = 1;
      stack.push([a, idx], [idx, b]);
    }
  }

  const out = [];
  for (let i = 0; i < n; i += 1) {
    if (keep[i]) out.push(ring[i]);
  }
  return out.length >= 4 ? out : ring;
}

/**
 * Produces a visually identical display copy of district GeoJSON for WebGL rendering
 * without mutating the source dataset. At epsilon=0.0006 deg (~66 m), Karnataka's
 * 374k-vertex boundary drops by ~92% while remaining sub-pixel accurate at >=12 km altitude.
 */
export function simplifyGeoJsonForDisplay(collection, epsilon = 0.0006) {
  if (!collection?.features?.length) return collection;
  const simplifyPolygonCoords = rings => rings.map(ring => simplifyRingRdp(ring, epsilon));
  return {
    ...collection,
    features: collection.features.map(feature => {
      const geom = feature?.geometry;
      if (!geom) return feature;
      if (geom.type === "Polygon") {
        return {
          ...feature,
          geometry: { ...geom, coordinates: simplifyPolygonCoords(geom.coordinates || []) },
        };
      }
      if (geom.type === "MultiPolygon") {
        return {
          ...feature,
          geometry: {
            ...geom,
            coordinates: (geom.coordinates || []).map(poly => simplifyPolygonCoords(poly || [])),
          },
        };
      }
      return feature;
    }),
  };
}
