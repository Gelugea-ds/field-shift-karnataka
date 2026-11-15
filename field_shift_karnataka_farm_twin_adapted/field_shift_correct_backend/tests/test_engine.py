from engine.suitability import score_crops
from engine.rotation import rank_rotations

def test_suitability_returns_sorted_scores():
    rows=score_crops({"mean_temperature_c":27,"rainfall_total_mm":500},
                     {"type":"red loam","ph":6.5,"irrigation_available":False})
    assert rows
    assert rows[0]["score"] >= rows[-1]["score"]

def test_rotation_result_shape():
    crops=score_crops({"mean_temperature_c":27,"rainfall_total_mm":500},
                      {"ph":6.5})
    rotations=rank_rotations(crops,years=3)
    assert rotations
    assert len(rotations[0]["sequence"]) == 3
