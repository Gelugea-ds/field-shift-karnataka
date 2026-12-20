import json
from datetime import date

import numpy as np
import pytest
from shapely.geometry import box

from nasa import gpm
from processing.product_qa import gpm_daily_precipitation


@pytest.fixture(autouse=True)
def isolate_legacy_gpm_granules(monkeypatch, tmp_path):
    monkeypatch.setattr(gpm, "legacy_download_root", lambda: tmp_path / "legacy-gpm")


def test_gpm_new_granules_use_configurable_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("FIELD_SHIFT_CACHE_DIR", str(tmp_path / "configured-cache"))
    assert gpm.download_root() == tmp_path / "configured-cache" / "gpm" / "granules"


def test_gpm_daily_units_fill_and_invalid_values():
    values, mask = gpm._daily_mm(np.array([[1.0, -9999.0, np.nan, -1.0]]), "mm/day", -9999.0)
    assert values[0, 0] == 1
    assert mask.tolist() == [[True, False, False, False]]
    rate, rate_mask = gpm._daily_mm(np.array([[2.0]]), "mm/hr")
    assert rate[0, 0] == 48
    assert rate_mask[0, 0]
    with pytest.raises(ValueError, match="Unsupported IMERG"):
        gpm._daily_mm(np.array([[1.0]]), "inches")


def test_gpm_district_area_weighted_spatial_mean_and_missing_coverage():
    # A 2x2 grid: one missing pixel; district includes all four cell centers.
    stats = gpm.district_day_statistics(
        np.array([[2.0, 4.0], [6.0, -9999.0]]),
        [15.05, 14.95], [75.05, 75.15], box(75.0, 14.9, 75.2, 15.1),
        "mm/day", -9999.0,
    )
    assert stats["valid_pixel_count"] == 3
    assert stats["district_pixel_count"] == 4
    assert stats["mean_precipitation_mm_day"] == pytest.approx(4.0, abs=0.02)
    assert stats["spatial_coverage_percentage"] == pytest.approx(75.0, abs=0.02)
    assert stats["missing_data_percentage"] == pytest.approx(25.0, abs=0.02)


def test_gpm_global_float32_grid_matches_local_subset_mask():
    lat = np.arange(-89.95, 90.0, 0.1, dtype=np.float32).astype("float64")
    lon = np.arange(-179.95, 180.0, 0.1, dtype=np.float32).astype("float64")
    geometry = box(75.91, 11.74, 77.13, 12.65)
    row = np.arange(lat.size, dtype="int32")[:, None]
    col = np.arange(lon.size, dtype="int32")[None, :]
    values = ((row * 7 + col * 13) % 100).astype("float32")
    half_x = np.median(np.diff(lon)) / 2 + 1e-6
    half_y = np.median(np.diff(lat)) / 2 + 1e-6
    x = np.flatnonzero((lon >= geometry.bounds[0] - half_x) & (lon <= geometry.bounds[2] + half_x))
    y = np.flatnonzero((lat >= geometry.bounds[1] - half_y) & (lat <= geometry.bounds[3] + half_y))
    full = gpm.district_day_statistics(values, lat, lon, geometry)
    subset = gpm.district_day_statistics(values[np.ix_(y, x)], lat[y], lon[x], geometry)
    assert full["district_pixel_count"] == subset["district_pixel_count"]
    assert full["valid_pixel_count"] == subset["valid_pixel_count"]
    assert full["mean_precipitation_mm_day"] == subset["mean_precipitation_mm_day"]


def test_gpm_date_range_validation():
    assert gpm._validate_range("2025-06-01", "2025-06-02") == (date(2025, 6, 1), date(2025, 6, 2))
    with pytest.raises(ValueError, match="on or after"):
        gpm._validate_range("2025-06-02", "2025-06-01")
    with pytest.raises(ValueError, match="limited"):
        gpm._validate_range("2024-12-31", "2026-01-01")


def test_gpm_cache_key_contains_canonical_inputs_and_processing_version(tmp_path, monkeypatch):
    monkeypatch.setattr(gpm, "cache_root", lambda: tmp_path)
    key = gpm.cache_key("Gadag", "2025-06-01", "2025-06-30")
    path = tmp_path / key / "summary.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"data_status": "available", "processed_at_utc": "2025-07-01T00:00:00+00:00"}))
    assert gpm.load_cached_summary("Gadag", "2025-06-01", "2025-06-30")["data_status"] == "cached"
    assert gpm.cache_key("Gadag", "2025-06-01", "2025-06-30") != gpm.cache_key("Gadag", "2025-06-02", "2025-06-30")


def test_gpm_missing_credentials_reports_unavailable_without_network(monkeypatch):
    monkeypatch.delenv("EARTHDATA_TOKEN", raising=False)
    monkeypatch.delenv("EARTHDATA_USERNAME", raising=False)
    monkeypatch.delenv("EARTHDATA_PASSWORD", raising=False)
    result = gpm.process_district("Gadag", "2025-06-01", "2025-06-02", box(75, 15, 75.2, 15.2))
    assert result["data_status"] == "unavailable"
    assert "EARTHDATA_TOKEN" in result["unavailable_reason"]


def test_gpm_recommendation_uses_one_precipitation_product_only():
    from engine.suitability import score_crops
    inputs = {"rainfall_total_mm": 200.0, "gpm_period_total_precipitation_mm": 800.0,
        "gpm_coverage_percentage": 95, "gpm_mean_spatial_coverage_percentage": 93,
        "gpm_date_range_matches_request": True, "gpm_period_season_compatible": True}
    rows = score_crops(inputs, {"ph": 6.2}, "kharif")
    assert rows
    assert all(row["rainfall_source_used"] == "NASA GPM IMERG Final V07" for row in rows)
    assert all("rainfall_total_mm" not in row["features_used"] for row in rows)
    low_coverage = score_crops({**inputs, "gpm_coverage_percentage": 30}, {"ph": 6.2}, "kharif")
    assert all(row["rainfall_source_used"] == "NASA POWER" for row in low_coverage)


def test_gpm_product_qa_preserves_daily_units_and_converts_only_rate():
    mmday, valid = gpm_daily_precipitation(np.array([1.0, -9999.0]), -9999.0, "mm/day")
    assert mmday[0] == 1 and not valid[1]
    rate, valid_rate = gpm_daily_precipitation(np.array([0.5]), units="mm/hr")
    assert rate[0] == 12 and valid_rate[0]


def test_gpm_earthdata_token_is_supported_without_persistence(monkeypatch):
    import sys
    from types import SimpleNamespace
    calls = []
    fake = SimpleNamespace(login=lambda **kwargs: calls.append(kwargs) or True)
    monkeypatch.setitem(sys.modules, "earthaccess", fake)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-only-token")
    monkeypatch.delenv("EARTHDATA_USERNAME", raising=False)
    monkeypatch.delenv("EARTHDATA_PASSWORD", raising=False)
    from nasa.earthdata import authenticate
    assert authenticate() is True
    assert calls == [{"strategy": "environment", "persist": False}]


def test_gpm_download_skips_complete_existing_granule(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    target = tmp_path / "one.nc4"
    import xarray as xr
    ds = xr.Dataset({"precipitation": (("lat", "lon"), np.ones((16, 16), dtype="float32"))},
        coords={"lat": np.arange(15.75, 14.15, -0.1), "lon": np.arange(74.25, 75.85, 0.1)})
    ds["precipitation"].attrs["units"] = "mm/day"
    ds.to_netcdf(target)
    calls = []
    fake = SimpleNamespace(download=lambda *args, **kwargs: calls.append(args) or [])
    monkeypatch.setitem(sys.modules, "earthaccess", fake)
    granule = SimpleNamespace(data_links=lambda: ["https://example.invalid/one.nc4"])
    from nasa.earthdata import download_granules
    assert download_granules([granule], tmp_path) == [target]
    assert calls == []


def test_gpm_reads_actual_daily_netcdf_variable_and_rejects_missing_variable(tmp_path):
    import xarray as xr
    path = tmp_path / "3B-DAY.MS.MRG.3IMERG.20250705-S000000-E235959.V07B.nc4"
    data = xr.Dataset({"precipitation": (("lat", "lon"), np.array([[2.0, 4.0], [6.0, 8.0]], dtype="float32")),
        "precipitation_cnt": (("lat", "lon"), np.array([[48, 48], [24, 0]], dtype="int8"))},
        coords={"lat": [15.05, 14.95], "lon": [75.05, 75.15]})
    data["precipitation"].attrs["units"] = "mm/day"
    data.to_netcdf(path)
    day, stats, provenance = gpm._read_daily_granule(path, box(75, 14.9, 75.2, 15.1))
    assert day == "2025-07-05"
    assert stats["mean_precipitation_mm_day"] == pytest.approx(5.0)
    assert stats["mean_valid_halfhour_samples"] == pytest.approx(30.0)
    assert provenance["source_variable"] == "precipitation"
    invalid = tmp_path / "3IMERG.20250705.bad.nc4"
    xr.Dataset({"other": (("lat", "lon"), np.ones((2, 2)))},
        coords={"lat": [15.05, 14.95], "lon": [75.05, 75.15]}).to_netcdf(invalid)
    with pytest.raises(ValueError, match="precipitation"):
        gpm._read_daily_granule(invalid, box(75, 14.9, 75.2, 15.1))


def test_gpm_api_cached_empty_invalid_and_process_missing_auth(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    import app as app_module
    monkeypatch.setattr(gpm, "credentials_configured", lambda: False)
    monkeypatch.setattr(app_module, "_fetch_district_feature",
        lambda name: (name, box(75, 15, 75.2, 15.2), []))
    monkeypatch.setattr(gpm, "load_cached_summary", lambda *args: None)
    monkeypatch.setattr(gpm, "cache_root", lambda: tmp_path)
    monkeypatch.delenv("EARTHDATA_TOKEN", raising=False)
    monkeypatch.delenv("EARTHDATA_USERNAME", raising=False)
    monkeypatch.delenv("EARTHDATA_PASSWORD", raising=False)
    client = TestClient(app_module.app)
    base = "/satellite/gpm/district/Gadag?start_date=2025-06-01&end_date=2025-06-02"
    response = client.get(base)
    assert response.status_code == 200
    assert response.json()["data_status"] == "unavailable"
    assert "POST /satellite/gpm/process" in response.json()["unavailable_reason"]
    invalid = client.get("/satellite/gpm/district/Gadag?start_date=bad&end_date=2025-06-02")
    assert invalid.status_code == 422
    reversed_range = client.get("/satellite/gpm/district/Gadag?start_date=2025-06-03&end_date=2025-06-02")
    assert reversed_range.status_code == 422
    missing = client.get("/satellite/gpm/district/Atlantis?start_date=2025-06-01&end_date=2025-06-02")
    assert missing.status_code == 404
    assert client.get("/satellite/gpm/status").status_code == 200
    assert client.get("/satellite/gpm/metadata").json()["doi"] == "10.5067/GPM/IMERGDF/DAY/07"
    process = client.post("/satellite/gpm/process?district=Gadag&start_date=2025-06-01&end_date=2025-06-02")
    assert process.status_code == 202
    assert process.json()["accepted"] is True
    progress = client.get("/satellite/gpm/process-status?district=Gadag&start_date=2025-06-01&end_date=2025-06-02")
    assert progress.status_code == 200
    assert progress.json()["stage"] == "failed"
    assert "credentials are not configured" in progress.json()["error"]


def test_gpm_harmony_spatial_subset_request_is_variable_and_bbox_limited(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace
    captured = {}
    class FakeRequest:
        def __init__(self, **kwargs):
            captured["request"] = kwargs
    class FakeClient:
        def __init__(self, **kwargs):
            captured["client"] = kwargs
        def submit(self, request):
            captured["submitted"] = request
            return "job-123"
        def wait_for_processing(self, job_id, show_progress=False):
            captured["waited"] = job_id
        def download_all(self, job_id, directory, overwrite=False):
            captured["download"] = (job_id, directory, overwrite)
            return [SimpleNamespace(result=lambda: tmp_path / "subset.nc4")]
    fake = SimpleNamespace(BBox=lambda *values: values, Client=FakeClient,
        Collection=lambda **kwargs: kwargs, Request=FakeRequest)
    monkeypatch.setitem(sys.modules, "harmony", fake)
    monkeypatch.setattr(gpm, "search_collections", lambda *args: [{"id": "C123-GES_DISC", "version_id": "07"}])
    granule = SimpleNamespace(concept_id="G123-GES_DISC")
    files, ids, job = gpm._download_spatial_subsets([granule], (75, 14, 76, 15),
        date(2025, 6, 1), date(2025, 6, 2), tmp_path)
    assert files == [tmp_path / "subset.nc4"]
    assert ids == ["G123-GES_DISC"] and job == "job-123"
    assert captured["request"]["variables"] == ["precipitation", "precipitation_cnt"]
    assert captured["request"]["spatial"] == (75, 14, 76, 15)
    assert "service_id" not in captured["request"]
    assert captured["request"]["format"] == "application/netcdf"
    assert captured["client"]["download_timeout"] == (10, 90)


def test_gpm_concept_id_uses_actual_earthaccess_metadata_shape():
    assert gpm._granule_id({"meta": {"concept-id": "G123-GES_DISC"}}) == "G123-GES_DISC"


def test_gpm_end_to_end_mocked_harmony_subset_processing_and_cache(monkeypatch, tmp_path):
    import xarray as xr
    from types import SimpleNamespace
    granule = SimpleNamespace(concept_id="G-TEST", data_links=lambda: ["https://example/GPM.20250601.nc4"])
    path = tmp_path / "3IMERG.20250601.mock.nc4"
    dataset = xr.Dataset({"precipitation": (("lat", "lon"), np.array([[2., 4.], [6., 8.]], dtype="float32"))},
        coords={"lat": [15.05, 14.95], "lon": [75.05, 75.15]})
    dataset["precipitation"].attrs["units"] = "mm/day"
    dataset.to_netcdf(path)
    monkeypatch.setattr(gpm, "cache_root", lambda: tmp_path / "cache")
    monkeypatch.setattr(gpm, "download_root", lambda: tmp_path / "downloads")
    monkeypatch.setattr(gpm, "credentials_configured", lambda: True)
    monkeypatch.setattr(gpm, "authenticate", lambda: True)
    monkeypatch.setattr(gpm, "search_product", lambda *args: [granule])
    monkeypatch.setattr(gpm, "collection_capabilities", lambda: {"status": "available"})
    monkeypatch.setattr(gpm, "_download_spatial_subsets", lambda *args: ([path], ["G-TEST"], "job-test"))
    result = gpm.process_district("Gadag", "2025-06-01", "2025-06-01", box(75, 14.9, 75.2, 15.1))
    assert result["data_status"] == "available", result.get("unavailable_reason")
    assert result["period_total_precipitation_mm"] == pytest.approx(5)
    assert result["valid_observation_days"] == 1
    assert result["provenance"]["retrieval_method"].startswith("NASA Harmony")
    assert result["provenance"]["granule_ids"] == ["G-TEST"]
    assert result["provenance"]["harmony_job_id"] == "job-test"
    cached = gpm.process_district("Gadag", "2025-06-01", "2025-06-01", box(75, 14.9, 75.2, 15.1))
    assert cached["data_status"] == "cached"


def test_gpm_capability_lookup_reports_supported_operations(monkeypatch):
    import requests
    class Response:
        def raise_for_status(self): pass
        def json(self): return {"spatial": {"bbox": True, "shape": True},
            "temporal": {"supported": True}, "variables": {"supported": True},
            "formats": ["application/netcdf"], "services": ["sds/HOSS-geographic"]}
    captured = {}
    monkeypatch.setattr(requests, "get", lambda *a, **kw: captured.update(url=a[0], params=kw["params"]) or Response())
    capabilities = gpm.collection_capabilities()
    assert captured["params"]["collectionId"] == "C2723754864-GES_DISC"
    assert capabilities["bbox"] and capabilities["shape"] and capabilities["temporal"] and capabilities["variable"]
    assert capabilities["formats"] == ["application/netcdf"]


def test_gpm_harmony_failure_does_not_download_full_global_granule(monkeypatch, tmp_path):
    import xarray as xr
    from types import SimpleNamespace
    granule = SimpleNamespace(concept_id="G-REALISTIC", data_links=lambda: ["https://example/GPM.20250601.nc4"])
    path = tmp_path / "3B-DAY.MS.MRG.3IMERG.20250601-S000000-E235959.V07B.nc4"
    dataset = xr.Dataset({"precipitation": (("lat", "lon"), np.array([[1., 3.], [5., 7.]], dtype="float32"))},
        coords={"lat": [15.05, 14.95], "lon": [75.05, 75.15]})
    dataset["precipitation"].attrs["units"] = "mm/day"
    dataset.to_netcdf(path)
    monkeypatch.setattr(gpm, "cache_root", lambda: tmp_path / "cache")
    monkeypatch.setattr(gpm, "download_root", lambda: tmp_path / "downloads")
    monkeypatch.setattr(gpm, "credentials_configured", lambda: True)
    monkeypatch.setattr(gpm, "authenticate", lambda: True)
    monkeypatch.setattr(gpm, "collection_capabilities", lambda: {"status": "available", "bbox": True})
    monkeypatch.setattr(gpm, "search_product", lambda *args: [granule] if args[3][0] <= "2025-06-01" <= args[3][1] else [])
    def fail_subset(*_args):
        raise RuntimeError("Harmony service unavailable")
    monkeypatch.setattr(gpm, "_download_spatial_subsets", fail_subset)
    monkeypatch.setenv("FIELD_SHIFT_GPM_BATCH_DAYS", "7")
    result = gpm.process_district("Gadag", "2025-06-01", "2025-06-02", box(75, 14.9, 75.2, 15.1))
    assert result["data_status"] == "unavailable"
    assert result["processing"]["granules_discovered"] == 1
    assert result["processing"]["granules_downloaded"] == 0
    assert "no files" in result["unavailable_reason"].casefold()
    assert "full global granules were not downloaded" in result["unavailable_reason"]
    assert "Harmony service unavailable" in result["unavailable_reason"]


def test_gpm_diagnostic_redacts_earthdata_secrets(monkeypatch):
    monkeypatch.setenv("EARTHDATA_TOKEN", "do-not-log-this")
    safe = gpm._redact_diagnostic({"message": "Authorization: Bearer do-not-log-this"})
    assert "do-not-log-this" not in safe
    assert "REDACTED" in safe


def test_gpm_queued_job_transitions_to_success(monkeypatch, tmp_path):
    monkeypatch.setattr(gpm, "cache_root", lambda: tmp_path)
    assert gpm.queue_processing("Gadag", "2025-06-01", "2025-06-01") is True
    assert gpm.processing_status("Gadag", "2025-06-01", "2025-06-01")["stage"] == "queued"
    assert gpm.queue_processing("Gadag", "2025-06-01", "2025-06-01") is False
    monkeypatch.setattr(gpm, "process_district", lambda *args: {"data_status": "available",
        "partial_success": False, "processing": {"granules_processed": 1}})
    gpm.run_queued_process("Gadag", "2025-06-01", "2025-06-01", box(75, 15, 75.2, 15.2))
    state = gpm.processing_status("Gadag", "2025-06-01", "2025-06-01")
    assert state["stage"] == "complete"
    assert state["data_status"] == "available"
    assert state["granules_processed"] == 1
