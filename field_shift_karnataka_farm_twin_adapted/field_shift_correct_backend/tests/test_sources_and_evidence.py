import json
from pathlib import Path

import pytest
import requests
from shapely.geometry import box, mapping

import app
from engine.suitability import score_crops
from engine.rotation import rank_rotations
from nasa import power


def test_power_retries_and_marks_live_response(monkeypatch, tmp_path):
    monkeypatch.setenv("FIELD_SHIFT_CACHE_DIR", str(tmp_path))
    calls = {"n": 0}

    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"properties": {"parameter": {"T2M": {"20260101": 22}}}}

    def get(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise requests.Timeout("transient")
        return Response()

    monkeypatch.setattr(power.requests, "get", get)
    monkeypatch.setattr(power.time, "sleep", lambda *_: None)
    payload = power.fetch_daily(12, 77, "2026-01-01", "2026-01-01")
    assert calls["n"] == 2
    assert payload["_field_shift_source_status"] == "live_nasa"


def test_power_uses_success_cache_without_network(monkeypatch, tmp_path):
    monkeypatch.setenv("FIELD_SHIFT_CACHE_DIR", str(tmp_path))

    class Response:
        def raise_for_status(self): pass
        def json(self): return {"properties": {"parameter": {"T2M": {"20260101": 22}}}}

    monkeypatch.setattr(power.requests, "get", lambda *a, **k: Response())
    first = power.fetch_daily(12, 77, "2026-01-01", "2026-01-01")
    def fail(*a, **k): raise AssertionError("cache should avoid a repeat request")
    monkeypatch.setattr(power.requests, "get", fail)
    second = power.fetch_daily(12, 77, "2026-01-01", "2026-01-01")
    assert first["_field_shift_source_status"] == "live_nasa"
    assert second["_field_shift_source_status"] == "cached_nasa"


def test_district_boundary_retries_then_uses_verified_cache(monkeypatch, tmp_path):
    monkeypatch.setenv("FIELD_SHIFT_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(app, "LOCAL_DISTRICT_BOUNDARIES", tmp_path / "no_local_layer.geojson")
    app._load_verified_local_boundaries.cache_clear()
    class Response:
        def raise_for_status(self): pass
        def json(self):
            return {"features": [{"type": "Feature", "properties": {"dtname": "Mysuru"},
                                  "geometry": mapping(box(76, 12, 77, 13))}]}
    calls = {"n": 0}
    def get(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1: raise requests.Timeout("transient")
        return Response()
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(app.time, "sleep", lambda *_: None)
    app._BOUNDARY_SOURCES.clear()
    _, _, _ = app._fetch_district_feature("Mysuru")
    assert calls["n"] == 2
    assert app._BOUNDARY_SOURCES["Mysuru"] == "live_nic_boundary"
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(requests.Timeout("offline")))
    _, geom, _ = app._fetch_district_feature("Mysuru")
    assert geom.is_valid
    assert app._BOUNDARY_SOURCES["Mysuru"] == "cached_nic_boundary"


@pytest.mark.parametrize("rain,irrigated", [(10, False), (1200, False), (10, True)])
def test_rainfall_and_irrigation_do_not_create_synthetic_precipitation(rain, irrigated):
    rows = score_crops({"rainfall_total_mm": rain}, {"ph": 6.2, "irrigation_available": irrigated})
    rice = next(row for row in rows if row["crop"] == "Rice")
    assert rice["scores"]["water"] == min(1, rain / 1200)
    assert rice["validation_status"] == "prototype_unvalidated"
    assert rice["evidence_coverage_pct"] == 40


def test_missing_measurements_report_zero_evidence_not_zero_values():
    rows = score_crops({}, {"type": "red loam", "ph": None}, "rabi")
    assert all(row["evidence_coverage_pct"] == 0 for row in rows)
    assert all(row["score"] is None for row in rows)
    assert rank_rotations(rows, years=3) == []
    assert all(any("No measured" in risk for risk in row["risks"]) for row in rows)
    assert all(any("not scored" in note for note in row["notes"]) for row in rows)


def test_rotation_filters_adjacent_same_family():
    rows = score_crops({"mean_temperature_c": 26, "rainfall_total_mm": 700}, {"ph": 6.5}, "kharif")
    rotations = rank_rotations(rows, years=3)
    families = {row["crop"]: row["family"] for row in rows}
    assert rotations
    assert all(len({families[a], families[b]}) == 2
               for rotation in rotations for a, b in zip(rotation["sequence"], rotation["sequence"][1:]))
    assert all(rotation["validation_status"] == "prototype_unvalidated" for rotation in rotations)


def test_rotation_first_phase_breaks_current_crop_family():
    rows=score_crops({"mean_temperature_c":26,"rainfall_total_mm":650},{"ph":6.3},"kharif")
    rotations=rank_rotations(rows,years=3,season="kharif",previous_crop="Ragi")
    families={row["crop"]:row["family"] for row in rows}
    assert rotations
    assert all(families[rotation["sequence"][0]]!="Poaceae" for rotation in rotations)


def test_crop_ph_season_and_extreme_temperature_sensitivity():
    acidic = score_crops({"mean_temperature_c": 100}, {"ph": 3.0}, "rabi")
    mild = score_crops({"mean_temperature_c": 25}, {"ph": 6.5}, "kharif")
    rice_acidic = next(row for row in acidic if row["crop"] == "Rice")
    rice_mild = next(row for row in mild if row["crop"] == "Rice")
    chickpea = next(row for row in mild if row["crop"] == "Chickpea")
    assert rice_acidic["scores"]["temperature"] == 0
    assert rice_acidic["scores"]["ph"] == 0
    assert rice_mild["scores"]["ph"] == 1
    assert chickpea["scores"]["season"] == 0
    assert any("supported season" in risk for risk in chickpea["risks"])


def test_soil_type_is_reported_without_unsourced_compatibility_rules():
    features={"mean_temperature_c":25,"rainfall_total_mm":500}
    red=score_crops(features,{"type":"red loam","ph":6.5},"kharif")
    black=score_crops(features,{"type":"black soil","ph":6.5},"kharif")
    assert [row["score"] for row in red]==[row["score"] for row in black]
    assert all(any("soil type" in note for note in row["notes"]) for row in red)


def test_full_district_boundary_inventory_validation():
    from shapely.geometry import box, mapping
    features = []
    for index, name in enumerate(app.DISTRICTS):
        x = 74.1 + (index % 6) * 0.11
        y = 12.1 + (index // 6) * 0.11
        features.append({"type": "Feature", "properties": {"dtname": name},
                         "geometry": mapping(box(x, y, x + 0.1, y + 0.1))})
    normalized = app._validate_boundary_collection({"type": "FeatureCollection", "features": features})
    assert normalized["district_count"] == 31
    assert "Vijayanagara" in [f["properties"]["dtname"] for f in normalized["features"]]
    with pytest.raises(ValueError, match="Expected 31 unique"):
        app._validate_boundary_collection({"type": "FeatureCollection", "features": features[:-1]})


def test_bundled_ksrsac_boundaries_include_vijayanagara_without_network(monkeypatch):
    app._load_verified_local_boundaries.cache_clear()
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(
        AssertionError("local authoritative layer should be used before NIC")))
    payload=app.karnataka_boundaries()
    assert payload["source"]=="local_ksrsac_geojson"
    assert payload["district_count"]==31
    name,geometry,_=app._fetch_district_feature("Vijayanagara")
    assert name=="Vijayanagara" and geometry.is_valid and geometry.area>0
    assert app._BOUNDARY_SOURCES[name]=="local_ksrsac_geojson"
    selector=app.karnataka_district_selector()
    assert selector["boundary_status"]=="verified_local"
    assert len(selector["districts"])==31
    app._load_verified_local_boundaries.cache_clear()
