import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from shapely.geometry import box, shape

from nasa import satellite_indices as service


def _raster_bytes(layer, crs=None, transform=None):
    import rasterio
    from rasterio.io import MemoryFile
    from rasterio.transform import from_origin

    crs = crs or "+proj=sinu +R=6371007.181 +lon_0=0 +x_0=0 +y_0=0 +units=m +no_defs"
    transform = transform or from_origin(-20015109.354, 10007554.677, service.MODIS_PIXEL_SIZE_METERS,
        service.MODIS_PIXEL_SIZE_METERS)
    dtype, value = {"NDVI": ("int16", 5000), "DetailedQA": ("uint16", 0),
        "SummaryQA": ("int32", 0)}[layer]
    with MemoryFile() as memory:
        with memory.open(driver="GTiff", width=8, height=8, count=1, dtype=dtype,
                crs=crs, transform=transform, nodata={"NDVI": -3000, "DetailedQA": 65535,
                    "SummaryQA": -1}[layer]) as dataset:
            dataset.write(np.full((8, 8), value, dtype=dtype), 1)
        return memory.read()


class _Response:
    def __init__(self, payload=None, content=b"", status=200):
        self.payload = payload or {}
        self.content = content
        self.status_code = status
        self.headers = {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.payload

    def iter_content(self, chunk_size):
        yield self.content


class _AppEEARSSession:
    def __init__(self, layer_metadata=None, raster_factory=None):
        self.layer_metadata = layer_metadata or {layer: {"Available": True}
            for layer in service.APPEEARS_MODIS_LAYERS.values()}
        self.raster_factory = raster_factory or _raster_bytes
        self.task_payload = None
        self.downloaded = []
        self.token_used = False

    def post(self, url, **kwargs):
        if url.endswith("/login"):
            return _Response({"token": "test-only-access-token"})
        if url.endswith("/task"):
            self.task_payload = kwargs["json"]
            return _Response({"task_id": "task-test-1"})
        raise AssertionError(f"Unexpected POST URL: {url}")

    def get(self, url, **kwargs):
        if url.endswith("/product/MOD13Q1.061"):
            return _Response(self.layer_metadata)
        if url.endswith("/spatial/proj"):
            return _Response([{"Name": "native", "Available": True}])
        if url.endswith("/task/task-test-1"):
            return _Response({"status": "done"})
        if url.endswith("/bundle/task-test-1"):
            names = []
            doy = date.fromisoformat("2025-09-14").timetuple().tm_yday
            for index, layer in enumerate(service.APPEEARS_MODIS_LAYERS):
                api_layer = service.APPEEARS_MODIS_LAYERS[layer]
                names.append({"file_id": str(index), "file_name":
                    f"MOD13Q1.061_{api_layer}_doy2025{doy:03d}000000_aid0001.tif"})
            return _Response({"files": names})
        if "/bundle/task-test-1/" in url:
            index = int(url.rsplit("/", 1)[1])
            layer = list(service.APPEEARS_MODIS_LAYERS)[index]
            self.downloaded.append(layer)
            return _Response(content=self.raster_factory(layer))
        raise AssertionError(f"Unexpected GET URL: {url}")


def test_appeears_success_requests_exact_area_date_layers_and_native_grid(monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("APPEEARS_USERNAME", "test-user")
    monkeypatch.setenv("APPEEARS_PASSWORD", "test-password")
    fake = _AppEEARSSession()
    monkeypatch.setattr(requests, "Session", lambda: fake)

    subsets, metadata = service._appeears_modis_subset("Mysuru", ["2025-09-14"], box(75, 12, 77, 13))

    assert set(subsets) == {"2025-09-14"}
    assert set(subsets["2025-09-14"]) == set(service.APPEEARS_MODIS_LAYERS)
    assert fake.task_payload["task_type"] == "area"
    assert fake.task_payload["params"]["dates"] == [{"startDate": "09-14-2025", "endDate": "09-14-2025"}]
    assert fake.task_payload["params"]["layers"] == [
        {"product": "MOD13Q1.061", "layer": layer}
        for layer in service.APPEEARS_MODIS_LAYERS.values()]
    assert fake.task_payload["params"]["output"]["projection"] == "native"
    assert metadata["files_downloaded"] == 3
    assert metadata["payload_bytes"] == sum(path.stat().st_size for path in subsets["2025-09-14"].values())


def test_appeears_missing_required_layer_fails_before_task_submission(monkeypatch, tmp_path):
    import requests

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("APPEEARS_USERNAME", "test-user")
    monkeypatch.setenv("APPEEARS_PASSWORD", "test-password")
    metadata = {layer: {"Available": True} for layer in service.APPEEARS_MODIS_LAYERS.values()}
    metadata.pop(service.APPEEARS_MODIS_LAYERS["SummaryQA"])
    fake = _AppEEARSSession(layer_metadata=metadata)
    monkeypatch.setattr(requests, "Session", lambda: fake)
    with pytest.raises(ValueError, match="Required AppEEARS MOD13Q1 layer"):
        service._appeears_modis_subset("Mysuru", ["2025-09-14"], box(75, 12, 77, 13))
    assert fake.task_payload is None


@pytest.mark.parametrize("bad_raster", [
    lambda layer: _raster_bytes(layer, crs="EPSG:4326"),
    lambda layer: _raster_bytes(layer, transform=__import__("rasterio").transform.from_origin(
        -20015109.354 + 17, 10007554.677, 250, 250)),
])
def test_appeears_invalid_crs_or_grid_is_rejected(tmp_path, bad_raster):
    paths = {}
    for key in service.APPEEARS_MODIS_LAYERS:
        path = tmp_path / f"{key}.tif"
        path.write_bytes(bad_raster(key))
        paths[key] = path
    with pytest.raises(ValueError, match="CRS|resolution|origin|lattice"):
        service._validate_appeears_modis_rasters({"2025-09-14": paths})


def test_appeears_fill_and_qa_rules_remain_strict():
    raw = np.array([5000, -3000, 10001, 1000], dtype="int16")
    detailed = np.array([0, 0, 0, 1], dtype="uint16")
    summary = np.array([0, 0, 0, 0], dtype="int32")
    valid = service.modis_qa_mask(raw, detailed, summary)
    scaled = service.scale_modis_ndvi(raw, valid)
    assert valid.tolist() == [True, False, False, False]
    assert scaled[0] == 0.5
    assert np.isnan(scaled[1:]).all()


@pytest.mark.parametrize("failure", [RuntimeError("AppEEARS authentication rejected"), TimeoutError("AppEEARS timed out")])
def test_appeears_failure_falls_back_to_full_tile_path(monkeypatch, tmp_path, failure):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setattr(service, "_appeears_modis_subset",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(failure))
    hdf = tmp_path / "MOD13Q1.A2025257.h25v07.061.fixture.hdf"
    hdf.write_bytes(b"fixture")
    monkeypatch.setattr(service, "_discover_and_download",
        lambda *_args: ([hdf], "live", 1, 1))
    monkeypatch.setattr(service, "_modis_granule_stats", lambda *_args: {
        "sum": 1.0, "count": 2, "min": 0.4, "max": 0.6, "district_pixels": 4,
        "qa_counts": {"district_pixels": 4, "summaryqa_good": 2}})
    result = service.process_district("modis", "Mysuru", "2025-09-14", "2025-09-14", box(75, 12, 77, 13))
    assert result["data_status"] == "available"
    assert result["retrieval_method"] == "earthdata_full_tile_fallback"
    assert result["retrieval_source"] == "CMR/Earthdata"
    assert "AppEEARS" in result["retrieval_fallback_reason"]


@pytest.mark.parametrize("failure", ["unauthorized", "timeout"])
def test_appeears_authentication_or_network_failure_uses_full_tile_fallback(monkeypatch, tmp_path, failure):
    import requests

    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    monkeypatch.setenv("APPEEARS_USERNAME", "test-user")
    monkeypatch.setenv("APPEEARS_PASSWORD", "never-print-this-password")

    class FailedSession:
        def post(self, *_args, **_kwargs):
            if failure == "timeout":
                raise requests.Timeout("AppEEARS connection timed out")
            return _Response(status=401)

    monkeypatch.setattr(requests, "Session", FailedSession)
    hdf = tmp_path / "MOD13Q1.A2025257.h25v07.061.fixture.hdf"
    hdf.write_bytes(b"fixture")
    monkeypatch.setattr(service, "_discover_and_download", lambda *_args: ([hdf], "live", 1, 1))
    monkeypatch.setattr(service, "_modis_granule_stats", lambda *_args: {
        "sum": 1.0, "count": 2, "min": 0.4, "max": 0.6, "district_pixels": 4,
        "qa_counts": {"district_pixels": 4, "summaryqa_good": 2}})
    result = service.process_district("modis", "Mysuru", "2025-09-14", "2025-09-14", box(75, 12, 77, 13))
    assert result["retrieval_method"] == "earthdata_full_tile_fallback"
    assert "never-print-this-password" not in json.dumps(result)


def test_appeears_processing_cache_version_bypasses_old_modis_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    from hashlib import sha256
    old_key = sha256(b"modis|mysuru|2025-09-14|2025-09-14|district-v2-center-pixel").hexdigest()
    new_key = service._key("modis", "Mysuru", "2025-09-14", "2025-09-14")
    assert new_key != old_key
    assert service._summary_path("modis", "Mysuru", "2025-09-14", "2025-09-14").parent.name == new_key
    granule = tmp_path / "MOD13Q1.A2025257.h25v07.061.fixture.hdf"
    granule.write_bytes(b"fixture")
    checkpoint = service._granule_checkpoint_path("modis", "Mysuru", granule, box(75, 12, 77, 13))
    stat = granule.stat()
    old_signature = f"satellite-indices-v3|modis|mysuru|{service._geometry_digest(box(75, 12, 77, 13))}|{granule.name}|{stat.st_size}|{stat.st_mtime_ns}"
    assert checkpoint.name != __import__("hashlib").sha256(old_signature.encode()).hexdigest() + ".json"


def test_appeears_outputs_match_existing_hdf_reference_statistics(monkeypatch, tmp_path):
    workspace = Path(__file__).resolve().parents[3]
    backend = Path(__file__).resolve().parents[1]
    reference = backend / ".cache" / "satellite_indices" / "granules" / "modis" / "MOD13Q1.A2025257.h25v07.061.2025275114530.hdf"
    output = workspace / ".tmp" / "fieldshift-modis-subset-test"
    report_path = output / "validation_report.json"
    if not reference.is_file() or not report_path.is_file():
        pytest.skip("The controlled Mysuru HDF and AppEEARS validation artifacts are not present.")
    monkeypatch.setattr(service, "_root", lambda: tmp_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    district_data = json.loads((backend / "data" / "karnataka_districts.geojson").read_text(encoding="utf-8"))
    feature = next(item for item in district_data["features"]
        if item.get("properties", {}).get("district", "").casefold() == "mysuru")
    geometry = shape(feature["geometry"])
    app_paths = {
        "NDVI": output / "MOD13Q1.061__250m_16_days_NDVI_doy2025257000000_aid0001.tif",
        "DetailedQA": output / "MOD13Q1.061__250m_16_days_VI_Quality_doy2025257000000_aid0001.tif",
        "SummaryQA": output / "MOD13Q1.061__250m_16_days_pixel_reliability_doy2025257000000_aid0001.tif",
    }
    subset_stats = service._modis_granule_stats(app_paths, geometry)
    full_stats = service._modis_granule_stats(reference, geometry)
    assert subset_stats["district_pixels"] == full_stats["district_pixels"] == report["district_statistics"]["appeears"]["district_denominator"]
    assert subset_stats["count"] == full_stats["count"] == report["district_statistics"]["appeears"]["valid_pixels"]
    assert subset_stats["qa_counts"] == full_stats["qa_counts"]
    assert subset_stats["sum"] == pytest.approx(full_stats["sum"], abs=1e-12)
    assert subset_stats["sum"] / subset_stats["count"] == pytest.approx(
        report["district_statistics"]["appeears"]["final_ndvi_mean"], abs=1e-12)
