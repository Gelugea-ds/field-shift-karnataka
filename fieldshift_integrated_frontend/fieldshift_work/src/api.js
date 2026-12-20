const API_BASE = (import.meta.env.VITE_API_BASE_URL || "/api").replace(/\/$/, "");
const REQUEST_TIMEOUT_MS = Number(import.meta.env.VITE_API_TIMEOUT_MS || 120000);

export async function apiRequest(path, options = {}) {
  const { timeoutMs, ...fetchOptions } = options;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs || REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(`${API_BASE}${path}`, {
      ...fetchOptions,
      signal: controller.signal,
      headers: { Accept: "application/json", ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers },
    });
    const body = await response.json().catch(() => null);
    if (!response.ok) {
      const detail = typeof body?.detail === "string" ? body.detail : `Request failed (${response.status})`;
      throw new Error(detail);
    }
    if (body == null) throw new Error("The API returned an empty or invalid response.");
    return body;
  } catch (error) {
    if (error.name === "AbortError") throw new Error("The request timed out. District climate sampling can take a while; try again.", { cause: error });
    if (error instanceof TypeError) throw new Error("Cannot reach the Field Shift API. Check that the backend is running.", { cause: error });
    throw error;
  } finally {
    clearTimeout(timer);
  }
}

export const getDistrictRecommendations = (payload) => apiRequest("/recommendations/district", {
  method: "POST", body: JSON.stringify(payload),
});

let boundariesPromise = null;
export const getDistrictBoundaries = () => {
  if (!boundariesPromise) {
    boundariesPromise = apiRequest("/karnataka/boundaries").catch(error => {
      boundariesPromise = null;
      throw error;
    });
  }
  return boundariesPromise;
};

const gpmPath = (district, startDate, endDate) => {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate });
  return `/satellite/gpm/district/${encodeURIComponent(district)}/timeseries?${query}`;
};

export const getGpmDistrict = (district, startDate, endDate) =>
  apiRequest(gpmPath(district, startDate, endDate));

export const processGpmDistrict = (district, startDate, endDate) => {
  const query = new URLSearchParams({ district, start_date: startDate, end_date: endDate });
  // New backend responds with an accepted job immediately; a timeout means a stale
  // synchronous backend is still running and should be restarted.
  return apiRequest(`/satellite/gpm/process?${query}`, { method: "POST", timeoutMs: 30000 });
};

export const getGpmProcessStatus = (district, startDate, endDate) => {
  const query = new URLSearchParams({ district, start_date: startDate, end_date: endDate });
  return apiRequest(`/satellite/gpm/process-status?${query}`);
};

const satelliteTimeseriesPath = (kind, district, startDate, endDate) => {
  const query = new URLSearchParams({ start_date: startDate, end_date: endDate });
  return `/satellite/${kind}/district/${encodeURIComponent(district)}/timeseries?${query}`;
};

export const getSatelliteTimeseries = (kind, district, startDate, endDate) =>
  apiRequest(satelliteTimeseriesPath(kind, district, startDate, endDate));

export const processSatelliteDistrict = (kind, district, startDate, endDate) => {
  const query = new URLSearchParams({ district, start_date: startDate, end_date: endDate });
  return apiRequest(`/satellite/${kind}/process?${query}`, { method: "POST", timeoutMs: 30000 });
};

export const getSatelliteProcessStatus = (kind, district, startDate, endDate) => {
  const query = new URLSearchParams({ district, start_date: startDate, end_date: endDate });
  return apiRequest(`/satellite/${kind}/process-status?${query}`);
};
