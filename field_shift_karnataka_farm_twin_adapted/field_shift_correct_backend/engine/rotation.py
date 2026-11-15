"""Simple rotation ranker with family-break and legume-diversification heuristics."""
from itertools import permutations
from engine.suitability import CROPS

def rank_rotations(crop_rankings, years=3, top_n=8, season=None, previous_crop=None):
    eligible=[r for r in crop_rankings if r.get("score") is not None and
              (season is None or season in r.get("supported_seasons",[]))]
    # Keep a broad candidate pool before applying family constraints so the
    # first-phase filter does not leave too few crops for a full sequence.
    candidates = [r["crop"] for r in eligible]
    info = {r["crop"]:r for r in crop_rankings}
    previous_key=(previous_crop or "").strip().casefold()
    previous_family=next((c.get("family") for c in CROPS if c["name"].casefold()==previous_key),None)
    if previous_key=="pulses": previous_family="Fabaceae"
    if previous_family:
        candidates=[name for name in candidates if info[name].get("family")!=previous_family]
    results=[]
    for seq in permutations(candidates, min(years, len(candidates))):
        if len(seq) != years: continue
        penalty=0; bonus=0; reasons=[]
        for a,b in zip(seq,seq[1:]):
            if a == b: penalty += 25
            # Avoid adjacent crops from the same botanical family as a conservative diversity heuristic.
            if info[a].get("family") and info[a].get("family") == info[b].get("family"):
                penalty += 18
                reasons.append(f"Adjacent {info[a]['family']} crops may carry shared nutrient and pest pressure.")
            if info[a]["legume"] and not info[b]["legume"]:
                bonus += 5
            elif not info[a]["legume"] and info[b]["legume"]:
                bonus += 8
        if any(info[a].get("family") == info[b].get("family") for a,b in zip(seq,seq[1:])):
            continue
        score = sum(info[c]["score"] for c in seq)/len(seq) + bonus - penalty
        if any(info[c]["legume"] for c in seq): reasons.append("Includes a legume phase to support rotation diversity.")
        if previous_family: reasons.append(f"First phase avoids following the current {previous_family} crop family.")
        elif previous_crop: reasons.append("Current crop is not mapped to a catalogue family; no first-phase family constraint was applied.")
        reasons.append("Family-diversity and legume scoring are heuristics; verify crop calendars, disease hosts, water, duration, soil health and local package of practices.")
        results.append({"sequence":list(seq),"score":round(score,1),"reasons":reasons,
                        "validation_status":"prototype_unvalidated",
                        "model_notice":"Prototype decision-support recommendation — requires local agronomist verification."})
    return sorted(results,key=lambda x:x["score"],reverse=True)[:top_n]
