"""Product-specific QA transformations. Functions operate on numpy arrays.

Thresholds are intentionally conservative and documented. Always retain source
granule IDs and QA provenance with derived rasters.
"""
import numpy as np

def smap_valid_mask(soil_moisture, retrieval_qual_flag):
    sm=np.asarray(soil_moisture,dtype="float32")
    q=np.asarray(retrieval_qual_flag)
    # V006 retrieval_quality_flag: bit 0 recommended quality (0=yes),
    # bit 1 retrieval attempted (0=yes), bit 2 retrieval successful (0=yes).
    good_quality=(q & 0b001)==0
    attempted=(q & 0b010)==0
    successful=(q & 0b100)==0
    return np.isfinite(sm) & (sm>=0.0) & (sm<=1.0) & good_quality & attempted & successful

def modis_vi_scale_and_mask(raw_vi, detailed_qa, strict=True):
    raw=np.asarray(raw_vi)
    qa=np.asarray(detailed_qa,dtype="uint16")
    modland=qa & 0b11
    usefulness=(qa >> 2) & 0b1111
    adjacent_cloud=(qa >> 8) & 1
    mixed_cloud=(qa >> 10) & 1
    snow=(qa >> 14) & 1
    shadow=(qa >> 15) & 1
    mask=np.isfinite(raw) & (raw>=-2000) & (raw<=10000)
    mask &= (modland==0)  # only VI produced with good MODLAND quality
    mask &= (usefulness<=1 if strict else usefulness<=2)
    mask &= (adjacent_cloud==0) & (mixed_cloud==0) & (snow==0) & (shadow==0)
    scaled=raw.astype("float32")*0.0001
    return np.where(mask,scaled,np.nan),mask

def ecostress_lste_mask_and_scale(lst_kelvin, qc, cloud=None, water=None):
    """Screen the V002 tiled GeoTIFF layers (LST is already Kelvin float)."""
    kelvin=np.asarray(lst_kelvin,dtype="float32")
    q=np.asarray(qc,dtype="uint16")
    # V002 tiled COG LST is float Kelvin (scale_factor=1). The 0.02
    # multiplier belongs to the packed HDF5 SDS, not this tiled GeoTIFF.
    mask=np.isfinite(kelvin) & (kelvin>=180.0) & (kelvin<=400.0) & ((q & 0b11)==0)
    if cloud is not None: mask &= (np.asarray(cloud)==0)
    if water is not None: mask &= (np.asarray(water)==0)
    celsius=kelvin-273.15
    return np.where(mask,celsius,np.nan),mask

def gpm_daily_precipitation(data, fill_value=None, units="mm/day"):
    """IMERG V07 daily `precipitation` is mm/day; convert explicitly if metadata says mm/hr."""
    a=np.asarray(data,dtype="float32")
    mask=np.isfinite(a) & (a>=0)
    if fill_value is not None: mask &= (a!=fill_value)
    normalized=str(units).lower().replace(" ","").replace("_","")
    if normalized in {"mm/day","mmday-1","mmd-1","mmday−1"}: pass
    elif normalized in {"mm/hr","mm/hour","mmh-1","mmhr-1"}: a=a*24.0
    else: raise ValueError(f"Unsupported IMERG precipitation units {units!r}; expected mm/day or mm/hr.")
    mask &= np.isfinite(a) & (a>=0)
    return np.where(mask,a,np.nan),mask
