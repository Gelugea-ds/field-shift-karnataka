import json

import h5py
import numpy as np
import pytest
from shapely.geometry import box

from nasa import satellite_indices as service


@pytest.fixture(autouse=True)
def prevent_live_appeears_requests(monkeypatch):
    """Legacy pipeline tests exercise CMR/full-tile behavior without live APIs."""
    monkeypatch.setattr(service, "_appeears_modis_subset",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("AppEEARS disabled in isolated test")))


def test_modis_scale_factor_valid_range_fill_and_qa():
    raw = np.array([[5000, -3000, 10001, 1000]], dtype="int16")
    detailed = np.array([[0, 0, 0, 1]], dtype="uint16")
    summary = np.array([[0, 0, 0, 0]], dtype="uint8")
    valid = service.modis_qa_mask(raw, detailed, summary)
    scaled = service.scale_modis_ndvi(raw, valid)
    assert valid.tolist() == [[True, False, False, False]]
    assert scaled[0, 0] == 0.5
    assert np.isnan(scaled[0, 1:]).all()


def test_modis_qa_rejects_poor_summary_quality_and_fill_qa():
    raw = np.array([1000, 2000, 3000, 4000])
    detailed = np.array([0, 0, 65535, 2], dtype="uint16")
    summary = np.array([0, 1, 0, 0])
    assert service.modis_qa_mask(raw, detailed, summary).tolist() == [True, False, False, False]


def test_modis_date_window_includes_overlapping_composite_start_before_request():
    from datetime import date
    assert service._granule_matches_range("modis", "2025-06-26", date(2025, 7, 1), date(2025, 7, 16))
    assert service._granule_matches_range("modis", "2025-07-12", date(2025, 7, 1), date(2025, 7, 16))
    assert not service._granule_matches_range("modis", "2025-06-10", date(2025, 7, 1), date(2025, 7, 16))


def test_smap_quality_mask_uses_recommended_quality_values_only():
    moisture = np.array([0.2, 0.3, 0.4, -9999, 1.2, 0.5])
    quality = np.array([0, 8, 1, 0, 0, 65534], dtype="uint16")
    assert service.smap_quality_mask(moisture, quality).tolist() == [True, True, False, False, False, False]


def test_smap_district_extraction_reads_hdf5_and_reports_spatial_coverage(tmp_path):
    path = tmp_path / "SMAP_L3_SM_P_E_20250701_R00000_001.h5"
    group_path = "Soil_Moisture_Retrieval_Data_AM"
    with h5py.File(path, "w") as h5:
        group = h5.create_group(group_path)
        group.create_dataset("soil_moisture", data=np.array([[0.2, 0.4], [0.6, -9999]], dtype="float32"))
        group.create_dataset("retrieval_qual_flag", data=np.array([[0, 8], [1, 0]], dtype="uint16"))
        group.create_dataset("latitude", data=np.array([[15.0, 15.0], [14.9, 14.9]], dtype="float32"))
        group.create_dataset("longitude", data=np.array([[75.0, 75.1], [75.0, 75.1]], dtype="float32"))
    result = service._read_smap_granule(path, box(74.95, 14.85, 75.15, 15.05))
    assert result["valid_pixel_count"] == 2
    assert result["district_pixel_count"] == 4
    assert result["mean"] == pytest.approx(0.3)
    assert result["am_mean"] == pytest.approx(0.3)
    assert result["pm_mean"] is None


def test_smap_v006_pm_algorithm_fields_are_read_with_suffixes(tmp_path):
    path = tmp_path / "SMAP_L3_SM_P_E_20250701_R19240_001.h5"
    with h5py.File(path, "w") as h5:
        group = h5.create_group("Soil_Moisture_Retrieval_Data_PM")
        group.create_dataset("soil_moisture_dca_pm", data=np.array([[0.25, -9999]], dtype="float32"))
        group.create_dataset("retrieval_qual_flag_dca_pm", data=np.array([[8, 0]], dtype="uint16"))
        group.create_dataset("latitude_pm", data=np.array([[15.0, 15.0]], dtype="float32"))
        group.create_dataset("longitude_pm", data=np.array([[75.0, 75.1]], dtype="float32"))
    result = service._read_smap_granule(path, box(74.95, 14.9, 75.05, 15.1))
    assert result["pm_mean"] == pytest.approx(0.25)
    assert result["am_mean"] is None
    assert result["valid_observation_count"] == 1


def test_modis_coverage_counts_pixel_centers_inside_district(tmp_path, monkeypatch):
    import rasterio
    from rasterio.transform import from_origin

    paths = {"NDVI": tmp_path / "ndvi.tif", "VI Quality": tmp_path / "qa.tif",
        "pixel reliability": tmp_path / "summary.tif"}
    dtypes = {"NDVI": "int16", "VI Quality": "uint16", "pixel reliability": "uint8"}
    values = {"NDVI": 5000, "VI Quality": 0, "pixel reliability": 0}
    for layer, path in paths.items():
        with rasterio.open(path, "w", driver="GTiff", height=2, width=2, count=1,
                dtype=dtypes[layer], crs="EPSG:4326", transform=from_origin(0, 2, 1, 1)) as dst:
            dst.write(np.full((2, 2), values[layer], dtype=dtypes[layer]), 1)
    monkeypatch.setattr(service, "_modis_subdataset",
        lambda _path, pattern: str(next(path for label, path in paths.items() if label in pattern)))
    triangle = {"type": "Polygon", "coordinates": [[[0, 0], [2, 0], [0, 2], [0, 0]]]}
    result = service._modis_granule_stats(tmp_path / "granule.hdf", triangle)
    assert result["district_pixels"] > 0
    assert result["count"] == result["district_pixels"]


def test_modis_rejects_qa_layers_with_misaligned_crs(tmp_path, monkeypatch):
    import rasterio
    from rasterio.transform import from_origin

    paths = {"NDVI": tmp_path / "ndvi.tif", "VI Quality": tmp_path / "qa.tif",
        "pixel reliability": tmp_path / "summary.tif"}
    for layer, path in paths.items():
        crs = "EPSG:3857" if layer == "VI Quality" else "EPSG:4326"
        transform = from_origin(0, 200000, 100000, 100000) if layer == "VI Quality" else from_origin(0, 2, 1, 1)
        dtype = "int16" if layer == "NDVI" else "uint16"
        with rasterio.open(path, "w", driver="GTiff", height=2, width=2, count=1,
                dtype=dtype, crs=crs, transform=transform) as dst:
            dst.write(np.zeros((2, 2), dtype=dtype), 1)
    monkeypatch.setattr(service, "_modis_subdataset",
        lambda _path, pattern: str(next(path for label, path in paths.items() if label in pattern)))
    with pytest.raises(ValueError, match="do not share the same spatial grid"):
        service._modis_granule_stats(tmp_path / "granule.hdf", box(0, 0, 2, 2))


def test_processed_summary_is_persisted_and_status_reports_completion(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    granule = tmp_path / "MOD13Q1.A2025177.h10v05.061.test.hdf"
    granule.write_bytes(b"cached fixture")
    monkeypatch.setattr(service, "_discover_and_download",
        lambda *args: ([granule], "cached", 0, 1))
    monkeypatch.setattr(service, "_modis_granule_stats", lambda *args: {
        "sum": 1.5, "count": 3, "min": 0.4, "max": 0.6, "district_pixels": 3})
    result = service.process_district("modis", "Mysuru", "2025-06-27", "2025-07-01", box(75, 12, 77, 13))
    assert result["data_status"] == "available"
    assert result["observations"][0]["date"] == "2025-06-26"
    assert service.processing_status("modis", "Mysuru", "2025-06-27", "2025-07-01")["stage"] == "completed"
    assert service.load_summary("modis", "Mysuru", "2025-06-27", "2025-07-01")["data_status"] == "cached"


def test_partial_valid_processing_reports_completed_with_gaps(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    granule = tmp_path / "MOD13Q1.A2025177.h10v05.061.test.hdf"
    granule.write_bytes(b"cached fixture")
    monkeypatch.setattr(service, "_discover_and_download",
        lambda *args: ([granule], "cached", 0, 1))
    monkeypatch.setattr(service, "_modis_granule_stats", lambda *args: {
        "sum": 0.5, "count": 1, "min": 0.5, "max": 0.5, "district_pixels": 4})
    service.process_district("modis", "Mysuru", "2025-06-27", "2025-07-01", box(75, 12, 77, 13))
    assert service.processing_status("modis", "Mysuru", "2025-06-27", "2025-07-01")["stage"] == "completed_with_gaps"


def test_processed_summary_cache_is_read_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    path = service._summary_path("modis", "Mysuru", "2025-07-01", "2025-07-16")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"data_status": "available", "observations": [{"date": "2025-07-01", "ndvi": 0.4}]}))
    result = service.load_summary("modis", "Mysuru", "2025-07-01", "2025-07-16")
    assert result["data_status"] == "cached"
    assert result["cache_status"] == "hit"


def test_unavailable_spatial_summary_is_cached_with_coverage_details(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    path = service._summary_path("smap", "Mysuru", "2025-09-22", "2025-09-22")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"data_status": "unavailable", "observations": [{
        "date": "2025-09-22", "soil_moisture_m3_m3": None,
        "partial_sample_mean_m3_m3": 0.2649, "valid_pixel_count": 49,
        "district_pixel_count": 79, "spatial_coverage_percentage": 62.03,
        "coverage_status": "insufficient_spatial_coverage"}],
        "minimum_spatial_coverage_percentage": 80}))
    result = service.load_summary("smap", "Mysuru", "2025-09-22", "2025-09-22")
    assert result["data_status"] == "unavailable"
    assert result["cache_status"] == "hit"
    row = result["observations"][0]
    assert row["soil_moisture_m3_m3"] is None
    assert row["spatial_coverage_percentage"] == 62.03


def test_process_reports_authentication_failure_without_network_or_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-secret-token")
    monkeypatch.setattr(service, "authenticate", lambda: (_ for _ in ()).throw(RuntimeError("NASA login failed")))
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: pytest.fail("CMR search must not run after auth failure"))
    result = service.process_district("smap", "Mysuru", "2025-07-01", "2025-07-01", box(75, 12, 77, 13))
    assert result["data_status"] == "unavailable"
    assert "NASA login failed" in result["unavailable_reason"]
    assert "test-secret-token" not in result["unavailable_reason"]
    assert service.processing_status("smap", "Mysuru", "2025-07-01", "2025-07-01")["stage"] == "failed"


def test_process_missing_auth_returns_honest_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    for variable in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    result = service.process_district("modis", "Mysuru", "2025-07-01", "2025-07-16", box(75, 12, 77, 13))
    assert result["data_status"] == "unavailable"
    assert result["valid_observation_count"] == 0
    assert result["observations"]
    assert all(row["ndvi"] is None for row in result["observations"])


def test_satellite_api_handlers_preserve_existing_gpm(monkeypatch):
    from fastapi import HTTPException
    import app as app_module

    monkeypatch.setattr(app_module, "_fetch_district_feature",
        lambda name: (name, box(75, 12, 77, 13), []))
    monkeypatch.setattr(service, "load_summary", lambda kind, district, start, end: {
        "data_status": "cached", "district": district, "start_date": start, "end_date": end,
        "product": service.PRODUCTS[kind]["short_name"], "version": service.PRODUCTS[kind]["version"],
        "observations": [], "valid_observation_count": 0})
    response = app_module.satellite_index_timeseries("modis", "Mysuru", "2025-07-01", "2025-07-16")
    assert response["product"] == "MOD13Q1"
    assert app_module.satellite_index_metadata("smap")["version"] == "006"
    assert app_module.gpm_metadata()["product"] == "GPM_3IMERGDF"
    with pytest.raises(HTTPException) as error:
        app_module.satellite_index_metadata("unknown")
    assert error.value.status_code == 404


def test_satellite_process_endpoint_queues_valid_request(monkeypatch):
    from fastapi import BackgroundTasks
    from fastapi.responses import JSONResponse
    import app as app_module

    monkeypatch.setattr(app_module, "_fetch_district_feature",
        lambda name: (name, box(75, 12, 77, 13), []))
    monkeypatch.setattr(service, "load_summary", lambda *args: {"data_status": "unavailable"})
    monkeypatch.setattr(service, "queue_processing", lambda *args: True)
    background = BackgroundTasks()
    response = app_module.satellite_index_process(background, "smap", "Mysuru", "2025-07-01", "2025-07-02")
    assert isinstance(response, JSONResponse)
    assert response.status_code == 202
    assert len(background.tasks) == 1




def test_granule_cache_is_reused_without_authentication_or_network(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    for variable in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    granule = tmp_path / "granules" / "modis" / "MOD13Q1.A2025185.h10v05.061.cached.hdf"
    granule.parent.mkdir(parents=True)
    granule.write_bytes(b"\x0e\x03\x13\x01" + b"x" * 2048)
    paths, source, downloaded, discovered = service._discover_and_download(
        "modis", "Mysuru", __import__("datetime").date(2025, 7, 4),
        __import__("datetime").date(2025, 7, 5), box(75, 12, 77, 13))
    assert paths == [granule]
    assert source == "cached"
    assert downloaded == 0
    assert discovered == 1


def test_granule_download_uses_earthaccess_and_caches_result(monkeypatch, tmp_path):
    from datetime import date
    from types import SimpleNamespace

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    class Response:
        status_code = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def iter_content(self, chunk_size): return iter([b"\x0e\x03\x13\x01" + b"x" * 2048])
    class Session:
        def get(self, *_args, **_kwargs): return Response()
    auth = SimpleNamespace(get_session=lambda: Session())
    monkeypatch.setattr(service, "authenticate", lambda: auth)
    remote = SimpleNamespace(data_links=lambda: ["https://example.invalid/MOD13Q1.A2025185.h10v05.061.test.hdf"])
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: [remote])
    destination = tmp_path / "granules" / "modis" / "MOD13Q1.A2025185.h10v05.061.test.hdf"

    paths, source, downloaded, discovered = service._discover_and_download(
        "modis", "Mysuru", date(2025, 7, 4), date(2025, 7, 5), box(75, 12, 77, 13))
    assert paths == [destination]
    assert source == "live"
    assert downloaded == 1
    assert discovered == 1


def test_granule_download_failure_returns_missing_observation(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    class Response:
        status_code = 403
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def iter_content(self, chunk_size): return iter([])
    class Session:
        def get(self, *_args, **_kwargs): return Response()
    auth = SimpleNamespace(get_session=lambda: Session())
    monkeypatch.setattr(service, "authenticate", lambda: auth)
    remote = SimpleNamespace(data_links=lambda: ["https://example.invalid/MOD13Q1.A2025185.h10v05.061.test.hdf"])
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: [remote])
    result = service.process_district(
        "modis", "Mysuru", "2025-07-04", "2025-07-05", box(75, 12, 77, 13))
    assert result["data_status"] == "unavailable"
    assert result["missing_observation_dates"]
    assert result["observations"][0]["ndvi"] is None
    assert service.processing_status("modis", "Mysuru", "2025-07-04", "2025-07-05")["granules_discovered"] == 1


def test_smap_granule_date_is_parsed_for_v006_filename():
    from pathlib import Path
    assert service._granule_day("smap", Path("SMAP_L3_SM_P_E_20250701_R19240_001.h5")) == "2025-07-01"


def test_all_requested_smap_daily_filenames_map_to_their_dates():
    from datetime import date, timedelta
    from pathlib import Path
    start = date(2025, 6, 1)
    days = [start + timedelta(days=offset) for offset in range(153)]
    filenames = [Path(f"SMAP_L3_SM_P_E_{day:%Y%m%d}_R19240_001.h5") for day in days]
    mapped = [service._granule_day("smap", path) for path in filenames]
    assert mapped == [day.isoformat() for day in days]
    assert len(set(mapped)) == 153


def test_download_retries_temporary_connection_error(monkeypatch, tmp_path):
    from types import SimpleNamespace
    import requests

    monkeypatch.setattr(service.time, "sleep", lambda _seconds: None)
    responses = iter([requests.ConnectionError("temporary DNS error")])
    calls = []

    class Response:
        status_code = 200
        headers = {}
        def __enter__(self): return self
        def __exit__(self, *_args): return False
        def iter_content(self, chunk_size): return iter([b"\x0e\x03\x13\x01" + b"x" * 2048])

    class Session:
        def get(self, *_args, **kwargs):
            calls.append(kwargs)
            try:
                error = next(responses)
            except StopIteration:
                return Response()
            raise error

    retries = []
    auth = SimpleNamespace(get_session=lambda: Session())
    result = service._download_data_link("modis",
        "https://example.invalid/MOD13Q1.A2025185.h10v05.061.test.hdf", tmp_path, auth,
        lambda attempt, delay, reason: retries.append((attempt, delay, reason)))
    assert result.is_file()
    assert len(calls) == 2
    assert retries and retries[0][0:2] == (1, 1)
    assert calls[0]["timeout"] == (service.DOWNLOAD_CONNECT_TIMEOUT_SECONDS, service.DOWNLOAD_READ_TIMEOUT_SECONDS)


def test_granule_download_concurrency_is_bounded(monkeypatch, tmp_path):
    from datetime import date
    from pathlib import Path
    from types import SimpleNamespace
    import threading
    import time

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    monkeypatch.setattr(service, "authenticate", lambda: object())
    granules = [SimpleNamespace(data_links=lambda tile=tile: [
        f"https://example.invalid/MOD13Q1.A2025185.h{tile:02d}v05.061.test.hdf"])
        for tile in range(5)]
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: granules)
    monkeypatch.setattr(service, "_verified_granule", lambda _kind, path:
        Path(path).is_file() and Path(path).stat().st_size > 1024)
    lock = threading.Lock()
    active = 0
    maximum = 0

    def download(_kind, _granule, links, root, _auth, _retry):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.03)
        path = Path(root) / Path(links[0]).name
        path.write_bytes(b"x" * 2048)
        with lock:
            active -= 1
        return [path]

    monkeypatch.setattr(service, "_download_granule", download)
    paths, _source, downloaded, discovered = service._discover_and_download(
        "modis", "Mysuru", date(2025, 7, 4), date(2025, 7, 5), box(75, 12, 77, 13))
    assert downloaded == discovered == len(paths) == 5
    assert maximum <= service.DOWNLOAD_WORKERS


def test_smap_units_require_volumetric_fraction(tmp_path):
    path = tmp_path / "units.h5"
    with h5py.File(path, "w") as h5:
        group = h5.create_group("Soil_Moisture_Retrieval_Data_AM")
        moisture = group.create_dataset("soil_moisture_dca", data=np.ones((1, 1), dtype="float32"))
        moisture.attrs["units"] = "cm**3/cm**3"
        service._validate_smap_units(group, "am")
        moisture.attrs["units"] = "kelvin"
        with pytest.raises(ValueError, match="volumetric fraction"):
            service._validate_smap_units(group, "am")


def test_smap_processing_resumes_from_processed_granule_checkpoint(monkeypatch, tmp_path):
    from pathlib import Path

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("FIELD_SHIFT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE", "40")
    granules_dir = tmp_path / "granules"
    granules_dir.mkdir()
    first = granules_dir / "SMAP_L3_SM_P_E_20250701_R19240_001.h5"
    second = granules_dir / "SMAP_L3_SM_P_E_20250702_R19240_001.h5"
    first.write_bytes(b"first")
    second.write_bytes(b"second")

    def discovery(*_args):
        service._progress("smap", "Mysuru", "2025-07-01", "2025-07-02",
            granules_discovered=2, granules_required=2, granules_cached=2,
            granules_downloaded=0, granules_failed=0, failed_granules=[],
            dates_with_granules=2, dates_required=2)
        return [first, second], "cached", 0, 2

    calls = []
    fail_second_once = {"value": True}

    def reader(path, _geometry, _progress=None):
        calls.append(path.name)
        if path == second and fail_second_once["value"]:
            fail_second_once["value"] = False
            raise OSError("temporary read interruption")
        return {"am_mean": 0.2, "pm_mean": None, "mean": 0.2,
            "valid_pixel_count": 1, "district_pixel_count": 2,
            "valid_observation_count": 1, "minimum": 0.2, "maximum": 0.2}

    monkeypatch.setattr(service, "_discover_and_download", discovery)
    monkeypatch.setattr(service, "_read_smap_granule", reader)
    first_result = service.process_district("smap", "Mysuru", "2025-07-01", "2025-07-02", box(75, 12, 77, 13))
    assert first_result["valid_observation_count"] == 1
    assert first_result["partial_success"] is True
    assert calls == [first.name, second.name]

    calls.clear()
    resumed = service.process_district("smap", "Mysuru", "2025-07-01", "2025-07-02", box(75, 12, 77, 13))
    assert resumed["valid_observation_count"] == 2
    assert resumed["data_status"] == "available"
    assert calls == [second.name]
    assert Path(service._summary_path("smap", "Mysuru", "2025-07-01", "2025-07-02")).is_file()


def test_smap_am_pm_district_denominator_uses_both_pass_geolocations(tmp_path):
    path = tmp_path / "SMAP_L3_SM_P_E_20250922_R19240_001.h5"
    with h5py.File(path, "w") as h5:
        am = h5.create_group("Soil_Moisture_Retrieval_Data_AM")
        am.create_dataset("soil_moisture_dca", data=np.full((2, 2), -9999, dtype="float32"))
        am.create_dataset("retrieval_qual_flag_dca", data=np.zeros((2, 2), dtype="uint16"))
        am.create_dataset("latitude", data=np.zeros((2, 2), dtype="float32"))
        am.create_dataset("longitude", data=np.zeros((2, 2), dtype="float32"))
        pm = h5.create_group("Soil_Moisture_Retrieval_Data_PM")
        moisture = pm.create_dataset("soil_moisture_dca_pm", data=np.array([[0.2, 0.3], [0.4, 0.5]], dtype="float32"))
        moisture.attrs["units"] = "m^3/m^3"
        pm.create_dataset("retrieval_qual_flag_dca_pm", data=np.zeros((2, 2), dtype="uint16"))
        pm.create_dataset("latitude_pm", data=np.full((2, 2), 12.0, dtype="float32"))
        pm.create_dataset("longitude_pm", data=np.full((2, 2), 75.0, dtype="float32"))
    result = service._read_smap_granule(path, box(74.9, 11.9, 75.1, 12.1))
    assert result["district_pixel_count"] == 4
    assert result["valid_pixel_count"] == 4
    assert result["mean"] == pytest.approx(0.35)


@pytest.mark.parametrize(("valid_pixels", "district_pixels", "coverage"), [(49, 0, 0.0), (49, 79, 62.03)])
def test_smap_never_reports_value_below_spatial_coverage_threshold(
        monkeypatch, tmp_path, valid_pixels, district_pixels, coverage):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("FIELD_SHIFT_SMAP_MIN_SPATIAL_COVERAGE_PERCENTAGE", "80")
    granule = tmp_path / "SMAP_L3_SM_P_E_20250922_R19240_001.h5"
    granule.write_bytes(b"fixture")
    monkeypatch.setattr(service, "_discover_and_download",
        lambda *_args: ([granule], "cached", 0, 1))
    monkeypatch.setattr(service, "_read_smap_granule", lambda *_args: {
        "am_mean": None, "pm_mean": 0.2649, "mean": 0.2649,
        "valid_pixel_count": valid_pixels, "district_pixel_count": district_pixels,
        "valid_observation_count": valid_pixels, "minimum": 0.2, "maximum": 0.3})
    result = service.process_district("smap", "Mysuru", "2025-09-22", "2025-09-22", box(75, 12, 77, 13))
    row = result["observations"][0]
    assert row["spatial_coverage_percentage"] == coverage
    assert row["soil_moisture_m3_m3"] is None
    assert row["partial_sample_mean_m3_m3"] == 0.2649
    assert row["coverage_status"] in {"insufficient_spatial_coverage", "no_district_pixels"}
    assert result["valid_observation_count"] == 0
    assert result["minimum_spatial_coverage_percentage"] == 80


def test_corrupt_cached_smap_granule_is_rejected(tmp_path):
    corrupt = tmp_path / "SMAP_L3_SM_P_E_20250922_R19240_001.h5"
    corrupt.write_bytes(b"not an HDF5 file" + b"x" * 4096)
    assert service._verified_granule("smap", corrupt) is False


def test_download_error_preserves_disk_full_diagnostic(caplog):
    import errno
    error = OSError(errno.ENOSPC, "No space left on device")
    message = service._download_error_text(error)
    assert "Insufficient disk space" in message
    assert "No space left on device" in message


def test_download_exception_log_contains_type_message_and_traceback(caplog):
    try:
        raise OSError(28, "No space left on device")
    except OSError as error:
        service._log_download_exception("SMAP_fixture.h5", 1, error)
    record = caplog.records[-1]
    assert "OSError" in record.message
    assert "No space left on device" in record.message
    assert "Traceback (most recent call last)" in record.message


def test_error_sanitizer_redacts_signed_download_query():
    message = service._safe_error("GET https://example.invalid/file.h5?X-Amz-Signature=secret&token=secret")
    assert "secret" not in message
    assert "[REDACTED_QUERY]" in message


def test_smap_verified_local_file_is_reused_without_network(monkeypatch, tmp_path):
    from datetime import date
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    for variable in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    path = tmp_path / "granules" / "smap" / "SMAP_L3_SM_P_E_20250922_R19240_001.h5"
    path.parent.mkdir(parents=True)
    with h5py.File(path, "w") as h5:
        group = h5.create_group("Soil_Moisture_Retrieval_Data_PM")
        group.create_dataset("soil_moisture_dca_pm", data=np.full((2, 2), 0.25, dtype="float32"))
        group.create_dataset("retrieval_qual_flag_dca_pm", data=np.zeros((2, 2), dtype="uint16"))
        group.create_dataset("latitude_pm", data=np.full((2, 2), 12, dtype="float32"))
        group.create_dataset("longitude_pm", data=np.full((2, 2), 75, dtype="float32"))
    paths, source, downloaded, discovered = service._discover_and_download(
        "smap", "Mysuru", date(2025, 9, 22), date(2025, 9, 22), box(75, 12, 76, 13))
    assert paths == [path]
    assert source == "cached"
    assert downloaded == 0
    assert discovered == 1


def test_disk_preflight_preserves_cache_and_skips_downloads(monkeypatch, tmp_path):
    from datetime import date
    from types import SimpleNamespace

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    monkeypatch.setattr(service, "authenticate", lambda: object())
    local = tmp_path / "granules" / "modis" / "MOD13Q1.A2025185.h10v05.061.cached.hdf"
    local.parent.mkdir(parents=True)
    local.write_bytes(b"\x0e\x03\x13\x01" + b"x" * 4096)
    remote_cached = SimpleNamespace(data_links=lambda: [
        "https://example.invalid/MOD13Q1.A2025185.h10v05.061.cached.hdf"])
    remote_missing = SimpleNamespace(data_links=lambda: [
        "https://example.invalid/MOD13Q1.A2025185.h11v05.061.missing.hdf"])
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: [remote_cached, remote_missing])
    monkeypatch.setattr(service.shutil, "disk_usage", lambda _root: SimpleNamespace(free=1024))
    monkeypatch.setattr(service, "_download_granule", lambda *_args: pytest.fail("disk preflight must skip download"))
    paths, _source, downloaded, _discovered = service._discover_and_download(
        "modis", "Mysuru", date(2025, 7, 4), date(2025, 7, 5), box(75, 12, 77, 13))
    status = service.processing_status("modis", "Mysuru", "2025-07-04", "2025-07-05")
    assert paths == [local]
    assert downloaded == 0
    assert status["granules_cached"] == 1
    assert status["granules_failed"] == 1
    assert "Insufficient cache disk space" in status["failed_granules"][0]["error"]
