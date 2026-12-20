import numpy as np
from processing.product_qa import smap_valid_mask,modis_vi_scale_and_mask,ecostress_lste_mask_and_scale,gpm_daily_precipitation

def test_smap_qa_masks_failed_and_invalid():
    sm=np.array([0.1,0.2,-9999,1.2])
    q=np.array([0,1,0,0])
    assert smap_valid_mask(sm,q).tolist()==[True,False,False,False]

def test_modis_scale_and_qa():
    raw=np.array([5000,6000,7000],dtype=np.int16)
    qa=np.array([0,1,3],dtype=np.uint16)
    scaled,mask=modis_vi_scale_and_mask(raw,qa)
    assert mask.tolist()==[True,False,False]
    assert np.isclose(scaled[0],0.5)

def test_ecostress_lste_tiled_cog_is_kelvin_not_packed_hdf():
    kelvin=np.array([300.0,310.0,np.nan,500.0],dtype=np.float32)
    qc=np.array([0,1,0,0],dtype=np.uint16)
    cloud=np.array([0,0,0,0],dtype=np.uint8)
    temp,mask=ecostress_lste_mask_and_scale(kelvin,qc,cloud)
    assert mask.tolist()==[True,False,False,False]
    assert np.isclose(temp[0],26.85,atol=0.02)

def test_gpm_nonnegative_daily():
    clean,mask=gpm_daily_precipitation(np.array([0,5,-1,np.nan]),fill_value=-9999)
    assert mask.tolist()==[True,True,False,False]


def test_smap_quality_flag_uses_bitfield_not_integer_equality():
    sm=np.array([0.12,0.14,0.16,0.18],dtype=np.float32)
    # bit 0 fail, bit 1 skipped, bit 2 unsuccessful; higher unrelated bits retained.
    flags=np.array([0,1,2,4],dtype=np.uint16)
    assert smap_valid_mask(sm,flags).tolist()==[True,False,False,False]
