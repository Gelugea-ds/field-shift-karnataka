import json

import h5py
import numpy as np
import pytest
from shapely.geometry import box

from nasa import satellite_indices as service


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


def test_processed_summary_cache_is_read_without_network(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    path = service._summary_path("modis", "Mysuru", "2025-07-01", "2025-07-16")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"data_status": "available", "observations": [{"date": "2025-07-01", "ndvi": 0.4}]}))
    result = service.load_summary("modis", "Mysuru", "2025-07-01", "2025-07-16")
    assert result["data_status"] == "cached"
    assert result["cache_status"] == "hit"


def test_process_reports_authentication_failure_without_network_or_secret(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-secret-token")
    monkeypatch.setattr(service, "authenticate", lambda: (_ for _ in ()).throw(RuntimeError("NASA login failed")))
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: pytest.fail("CMR search must not run after auth failure"))
    result = service.process_district("smap", "Mysuru", "2025-07-01", "2025-07-01", box(75, 12, 77, 13))
    assert result["data_status"] == "unavailable"
    assert "NASA login failed" in result["unavailable_reason"]
    assert "test-secret-token" not in result["unavailable_reason"]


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




def test_granule_cache_is_reused_without_authentication_or_network(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    for variable in ("EARTHDATA_TOKEN", "EARTHDATA_USERNAME", "EARTHDATA_PASSWORD"):
        monkeypatch.delenv(variable, raising=False)
    granule = tmp_path / "granules" / "modis" / "MOD13Q1.A2025185.h10v05.061.cached.hdf"
    granule.parent.mkdir(parents=True)
    granule.write_bytes(b"cached local granule")
    paths, source, downloaded, discovered = service._discover_and_download(
        "modis", "Mysuru", __import__("datetime").date(2025, 7, 4),
        __import__("datetime").date(2025, 7, 5), box(75, 12, 77, 13))
    assert paths == [granule]
    assert source == "cached"
    assert downloaded == 0
    assert discovered == 1


def test_granule_download_uses_earthaccess_and_caches_result(monkeypatch, tmp_path):
    import sys
    from datetime import date
    from types import SimpleNamespace

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    monkeypatch.setattr(service, "authenticate", lambda: True)
    remote = SimpleNamespace(data_links=lambda: ["https://example.invalid/MOD13Q1.A2025185.h10v05.061.test.hdf"])
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: [remote])
    destination = tmp_path / "granules" / "modis" / "MOD13Q1.A2025185.h10v05.061.test.hdf"

    def download(granules, local_path):
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(b"x" * 2048)
        return [destination]

    monkeypatch.setitem(sys.modules, "earthaccess", SimpleNamespace(download=download))
    paths, source, downloaded, discovered = service._discover_and_download(
        "modis", "Mysuru", date(2025, 7, 4), date(2025, 7, 5), box(75, 12, 77, 13))
    assert paths == [destination]
    assert source == "live"
    assert downloaded == 1
    assert discovered == 1


def test_granule_download_failure_returns_missing_observation(monkeypatch, tmp_path):
    import sys
    from datetime import date
    from types import SimpleNamespace

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("EARTHDATA_TOKEN", "test-token")
    monkeypatch.setattr(service, "authenticate", lambda: True)
    remote = SimpleNamespace(data_links=lambda: ["https://example.invalid/MOD13Q1.A2025185.h10v05.061.test.hdf"])
    monkeypatch.setattr(service, "search_product", lambda *args, **kwargs: [remote])
    monkeypatch.setitem(sys.modules, "earthaccess", SimpleNamespace(download=lambda *args, **kwargs: None))
    result = service.process_district(
        "modis", "Mysuru", "2025-07-04", "2025-07-05", box(75, 12, 77, 13))
    assert result["data_status"] == "unavailable"
    assert result["missing_observation_dates"]
    assert result["observations"][0]["ndvi"] is None
    assert service.processing_status("modis", "Mysuru", "2025-07-04", "2025-07-05")["granules_discovered"] == 1
