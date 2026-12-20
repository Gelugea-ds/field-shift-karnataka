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
  const height = Math.max(240000, Math.min(720000, span * 185000));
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
    return { longitude: 76.25, latitude: 14.95, height: 1580000 };
  }
  const latSpan = north - south;
  const lonSpan = east - west;
  const span = Math.max(latSpan * 1.38, lonSpan * 1.15);
  return {
    longitude: (west + east) / 2,
    latitude: (south + north) / 2,
    height: Math.max(1350000, Math.min(2050000, span * 190000)),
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
