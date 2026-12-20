from fastapi.testclient import TestClient
import app as app_module

def test_district_recommendation_route_with_mocked_external_sources(monkeypatch):
    # Isolate application flow from live GIS, NASA and raster files.
    monkeypatch.setattr(app_module,"_fetch_district_feature",
        lambda name: (name, __import__("shapely.geometry").geometry.box(75.0,15.0,76.0,16.0),
                      [{"properties":{"dtname":name}}]))
    monkeypatch.setattr(app_module,"_power_district_summary",
        lambda geom,start,end: {
            "mean_temperature_c":27.0,"rainfall_total_mm":420.0,
            "mean_relative_humidity_pct":65.0,"sample_points":3,
            "source":"MOCK NASA POWER"})
    monkeypatch.setattr(app_module,"extract_district_features",
        lambda geom: {"smap_soil_moisture":0.22,
                      "gpm_seasonal_rainfall_mm":390.0,
                      "modis_ndvi":0.58,
                      "ecostress_lst_c":None,
                      "srtm_elevation_m":700.0,
                      "gaez_suitability_by_crop":{"Ragi":75.0},
                      "_provenance":{"test":"mocked"}})
    monkeypatch.setattr(app_module.gpm_service,"load_cached_summary",lambda *args:None)
    client=TestClient(app_module.app)
    response=client.post("/recommendations/district",json={
        "district":"Dharwad","start_date":"2026-06-01","end_date":"2026-10-31",
        "soil_type":"red loam","soil_ph":6.4,
        "irrigation_available":False,"season":"kharif","priority":"water_saving"})
    assert response.status_code==200,response.text
    data=response.json()
    assert data["district"]=="Dharwad"
    assert data["features"]["gpm_seasonal_rainfall_mm"]==390.0
    assert len(data["crop_recommendations"])>0
    assert len(data["rotation_options"])>0
    # GAEZ is crop-specific: only Ragi should receive a GAEZ feature contribution.
    ragi=next(x for x in data["crop_recommendations"] if x["crop"]=="Ragi")
    maize=next(x for x in data["crop_recommendations"] if x["crop"]=="Maize")
    assert "gaez_suitability_by_crop:Ragi" in ragi["features_used"]
    assert "gaez_suitability_by_crop:Maize" not in maize["features_used"]
    assert data["rainfall_evidence"]["data_status"]=="unavailable"
    assert data["rainfall_evidence"]["recommendation_influenced"] is False
    assert ragi["rainfall_source_used"]=="NASA POWER"
    assert "gpm_seasonal_rainfall_mm" not in ragi["features_used"]


def test_full_granule_download_route_rejects_products_with_subset_workflows():
    client=TestClient(app_module.app)
    response=client.post("/earthdata/smap/download",params={
        "west":74.0,"south":11.5,"east":78.6,"north":18.5,
        "start":"2026-06-01","end":"2026-06-07"})
    assert response.status_code==409
    assert "spatial-subset workflow" in response.json()["detail"]


def _mocked_district_recommendation(monkeypatch, cached_gpm):
    from shapely.geometry import box
    monkeypatch.setattr(app_module,"_fetch_district_feature",
        lambda name:(name,box(75.0,15.0,76.0,16.0),[{"properties":{"dtname":name}}]))
    monkeypatch.setattr(app_module,"_power_district_summary",
        lambda geom,start,end:{"mean_temperature_c":27.0,"rainfall_total_mm":420.0,
            "mean_relative_humidity_pct":65.0,"sample_points":3,"source":"MOCK NASA POWER"})
    monkeypatch.setattr(app_module,"extract_district_features",
        lambda geom:{"smap_soil_moisture":0.22,"gpm_seasonal_rainfall_mm":390.0,
            "modis_ndvi":0.58,"_provenance":{"test":"mocked"}})
    monkeypatch.setattr(app_module.gpm_service,"load_cached_summary",lambda *args:cached_gpm)
    req=app_module.DistrictFarmRequest(district="Bengaluru Urban",start_date="2025-07-01",
        end_date="2025-07-16",soil_ph=6.4,irrigation_available=False,
        season="kharif",priority="water_saving")
    return app_module.district_recommendations(req)


def test_gpm_rainfall_evidence_is_exact_period_and_informational(monkeypatch):
    gpm={"data_status":"available","source_status":"live_nasa","district":"Bengaluru Urban",
        "product":"GPM_3IMERGDF","version":"07","run":"Final",
        "start_date":"2025-07-01","end_date":"2025-07-16",
        "period_total_precipitation_mm":28.061,"mean_daily_precipitation_mm":1.754,
        "valid_observation_days":16,"requested_observation_days":16,"coverage_percentage":100.0,
        "mean_spatial_coverage_percentage":91.0,"missing_observation_dates":[],"observations":[]}
    with_gpm=_mocked_district_recommendation(monkeypatch,gpm)
    evidence=with_gpm["rainfall_evidence"]
    assert evidence["data_status"]=="available"
    assert evidence["district"]=="Bengaluru Urban"
    assert evidence["observation_period"]=={"start":"2025-07-01","end":"2025-07-16"}
    assert evidence["period_total_rainfall_mm"]==28.061
    assert evidence["mean_daily_rainfall_mm_day"]==1.754
    assert evidence["valid_observation_days"]==16
    assert evidence["coverage_percentage"]==100.0
    assert evidence["recommendation_influenced"] is False
    rankings_with_gpm=with_gpm["crop_recommendations"]

    without_gpm=_mocked_district_recommendation(monkeypatch,None)
    assert without_gpm["rainfall_evidence"]["data_status"]=="unavailable"
    assert without_gpm["crop_recommendations"]==rankings_with_gpm
    assert without_gpm["rotation_options"]==with_gpm["rotation_options"]


def test_gpm_partial_mysuru_missing_dates_are_preserved_not_zero(monkeypatch):
    gpm={"data_status":"available","source_status":"mixed_live_cached","district":"Mysuru",
        "product":"GPM_3IMERGDF","version":"07","run":"Final",
        "start_date":"2025-07-01","end_date":"2025-07-16",
        "period_total_precipitation_mm":101.765,"mean_daily_precipitation_mm":7.269,
        "valid_observation_days":14,"requested_observation_days":16,"coverage_percentage":87.5,
        "mean_spatial_coverage_percentage":92.0,"missing_observation_dates":["2025-07-06","2025-07-07"],
        "observations":[{"date":"2025-07-06","mean_precipitation_mm_day":None},
                       {"date":"2025-07-07","mean_precipitation_mm_day":None}]}
    monkeypatch.setattr(app_module,"_fetch_district_feature",lambda name:(name,
        __import__("shapely.geometry").geometry.box(75.0,15.0,76.0,16.0),[]))
    monkeypatch.setattr(app_module,"_power_district_summary",lambda *args:{"rainfall_total_mm":420.0})
    monkeypatch.setattr(app_module,"extract_district_features",lambda *args:{})
    monkeypatch.setattr(app_module.gpm_service,"load_cached_summary",lambda *args:gpm)
    req=app_module.DistrictFarmRequest(district="Mysuru",start_date="2025-07-01",end_date="2025-07-16")
    result=app_module.district_recommendations(req)
    evidence=result["rainfall_evidence"]
    assert evidence["valid_observation_days"]==14
    assert evidence["requested_observation_days"]==16
    assert evidence["coverage_percentage"]==87.5
    assert evidence["missing_dates"]==["2025-07-06","2025-07-07"]
    assert evidence["period_total_rainfall_mm"]==101.765
    assert evidence["recommendation_influenced"] is False


def test_district_boundary_timeout_has_safe_actionable_error(monkeypatch):
    def timeout(_district):
        raise RuntimeError("NIC GIS district boundary service timed out. District recommendations are unavailable until the boundary service responds.")

    monkeypatch.setattr(app_module, "_fetch_district_feature", timeout)
    client = TestClient(app_module.app)
    response = client.post("/recommendations/district", json={
        "district": "Mysuru", "start_date": "2025-06-01", "end_date": "2025-06-10"
    })
    assert response.status_code == 502
    assert response.json()["detail"].startswith("NIC GIS district boundary service timed out")
    assert "ConnectTimeoutError" not in response.text
