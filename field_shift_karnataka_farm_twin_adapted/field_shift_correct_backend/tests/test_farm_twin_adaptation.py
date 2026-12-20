from processing.climate_analysis import analyze_daily_parameters, seasonal_rainfall
from processing.evidence import build_evidence_report
from processing.snapshot import write_snapshot, read_snapshot
from engine.scenarios import evaluate_scenarios


def test_climate_analysis_indicators():
    p={"PRECTOTCORR":{"20240101":0,"20240102":0,"20240103":4,"20250101":2,"20250102":3},
       "T2M":{"20240101":25,"20240102":26,"20240103":27},
       "T2M_MAX":{"20240101":30,"20240102":31,"20240103":32}}
    r=analyze_daily_parameters(p)
    assert r["longest_dry_spell_days"]==2
    assert r["annual_rainfall_mm"]["2024"]==4
    assert r["annual_rainfall_p20_mm"] is not None


def test_missing_rainfall_day_breaks_dry_spell():
    p={"PRECTOTCORR":{"20240101":0,"20240103":0}}
    r=analyze_daily_parameters(p)
    assert r["longest_dry_spell_days"]==1
    assert r["rainfall_completeness_pct"]==66.7


def test_seasonal_rainfall():
    p={"PRECTOTCORR":{"20240601":10,"20240701":20,"20250101":50}}
    r=seasonal_rainfall(p,[6,7,8,9,10])
    assert r["annual_seasonal_totals_mm"]=={"2024":30.0}


def test_evidence_missing_is_explicit():
    r=build_evidence_report({"mean_temperature_c":25})
    assert r["available_feature_count"]==1
    assert any(x["status"]=="not_configured_or_missing" for x in r["evidence"])


def test_snapshot_checksum(tmp_path):
    p=tmp_path/"snapshot.json"
    write_snapshot({"x":1},p)
    assert read_snapshot(p)=={"x":1}


def test_scenario_engine_returns_four_scenarios():
    features={"mean_temperature_c":27,"rainfall_total_mm":500}
    result=evaluate_scenarios(features,{"ph":6.5,"irrigation_available":False})
    assert set(result["scenarios"])=={"baseline","dry","wet","hot"}
