"""Process downloaded NASA granules into QA-screened derivatives.

Supported:
- MODIS MOD13Q1 HDF-EOS via GDAL/rasterio subdatasets (NDVI/EVI + DetailedQA).
- GPM IMERG V07 daily NetCDF (`precipitation`, mm/day) via xarray.
- ECOSTRESS L2T LSTE tiled COG layers when LST/QC/cloud/water GeoTIFFs are present.
- SMAP HDF5 QA screening export to compressed NPZ. Geospatial conversion is a separate
  step because the product's EASE-Grid geolocation must be preserved correctly.
"""
from pathlib import Path
import argparse, json, sys, re, os
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from processing.product_qa import (smap_valid_mask,modis_vi_scale_and_mask,
    ecostress_lste_mask_and_scale,gpm_daily_precipitation)

ROOT=Path(__file__).resolve().parents[1]
OUT=Path(os.getenv("FIELD_SHIFT_PROCESSED_DIR", ROOT/"processed")); OUT.mkdir(parents=True,exist_ok=True)


def _write_geotiff(path, array, lat, lon, units, tags=None):
    import rasterio
    from rasterio.transform import from_origin
    a=np.asarray(array,dtype="float32")
    lat=np.asarray(lat,dtype="float64"); lon=np.asarray(lon,dtype="float64")
    if a.ndim!=2 or a.shape!=(len(lat),len(lon)):
        raise ValueError(f"Expected 2-D (lat,lon) array, got {a.shape}, lat={len(lat)}, lon={len(lon)}")
    dy=float(np.median(np.abs(np.diff(lat))))
    dx=float(np.median(np.abs(np.diff(lon))))
    if not np.all(np.isfinite([dx,dy])) or dx<=0 or dy<=0:
        raise ValueError("Could not infer regular latitude/longitude grid spacing")
    if lat[0] < lat[-1]:  # raster rows must run north to south
        a=np.flipud(a); lat=lat[::-1]
    if lon[0] > lon[-1]:
        a=np.fliplr(a); lon=lon[::-1]
    transform=from_origin(float(lon[0])-dx/2,float(lat[0])+dy/2,dx,dy)
    profile={"driver":"GTiff","height":a.shape[0],"width":a.shape[1],"count":1,
             "dtype":"float32","crs":"EPSG:4326","transform":transform,
             "nodata":-9999.0,"compress":"deflate"}
    with rasterio.open(path,"w",**profile) as dst:
        dst.write(np.where(np.isfinite(a),a,-9999.0).astype("float32"),1)
        dst.update_tags(1,units=units,**(tags or {}))
    return path


def process_gpm(path):
    import xarray as xr
    ds=xr.open_dataset(path)
    if "precipitation" not in ds:
        raise KeyError(f"{path}: IMERG V07 daily variable 'precipitation' not found; found {list(ds.data_vars)}")
    da=ds["precipitation"]
    fill=da.attrs.get("_FillValue",da.encoding.get("_FillValue"))
    units=da.attrs.get("units","")
    cleaned,mask=gpm_daily_precipitation(da.values,fill,units)
    # Export only when the source has regular 1-D latitude and longitude coordinates.
    lat_name=next((n for n in ("lat","latitude") if n in ds.coords),None)
    lon_name=next((n for n in ("lon","longitude") if n in ds.coords),None)
    if not lat_name or not lon_name:
        raise ValueError(f"IMERG file lacks 1-D lat/lon coordinates; coordinates={list(ds.coords)}")
    lat=ds[lat_name].values; lon=ds[lon_name].values
    # Remove singleton time dimension if present; reject multi-time arrays in a daily granule.
    while cleaned.ndim>2:
        axis=next((i for i,n in enumerate(da.dims) if n not in (lat_name,lon_name)),None)
        if axis is None or cleaned.shape[axis]!=1:
            raise ValueError(f"Expected one daily 2-D precipitation slice, got dims={da.dims}, shape={cleaned.shape}")
        cleaned=np.squeeze(cleaned,axis=axis)
    # Reorder dimensions to (latitude, longitude), regardless of source order.
    dim_names=[d for d in da.dims if d in (lat_name,lon_name)]
    if len(dim_names)==2 and dim_names != [lat_name,lon_name]:
        cleaned=np.transpose(cleaned,(dim_names.index(lat_name),dim_names.index(lon_name)))
        mask=np.transpose(mask,(dim_names.index(lat_name),dim_names.index(lon_name)))
    out=OUT/(Path(path).stem+"_GPM_QA.tif")
    _write_geotiff(out,cleaned,lat,lon,"mm/day",
        {"source_variable":"precipitation","source_units":units,"qa_rule":"finite, nonnegative and fill-value masked; daily mm/day preserved or rate converted to mm/day",
         "source_file":str(path)})
    meta={"input":str(path),"output":str(out),"valid_pixels":int(mask.sum()),
          "total_pixels":int(mask.size),"units":"mm/day"}
    out.with_suffix(".json").write_text(json.dumps(meta,indent=2),encoding="utf-8")
    return meta

def _subdataset(ds, term):
    candidates=[s for s in ds.subdatasets if term.lower() in s.lower()]
    if not candidates: raise KeyError(f"Could not find {term} subdataset in {ds.name}: {ds.subdatasets}")
    return candidates[0]

def process_modis(path):
    import rasterio
    with rasterio.open(path) as root:
        ndvi_name=_subdataset(root,"NDVI")
        qa_name=_subdataset(root,"DetailedQA")
    with rasterio.open(ndvi_name) as nd, rasterio.open(qa_name) as qa:
        raw=nd.read(1); q=qa.read(1)
        scaled,valid=modis_vi_scale_and_mask(raw,q)
        profile=nd.profile.copy(); profile.update(dtype="float32",nodata=-9999.0,count=1,compress="deflate")
        out=OUT/(Path(path).stem+"_NDVI_QA.tif")
        arr=np.where(valid,scaled,-9999.0).astype("float32")
        with rasterio.open(out,"w",**profile) as dst:
            dst.write(arr,1); dst.update_tags(1,units="1",scale_applied="0.0001",
                QA_rule="MODLAND good; usefulness<=1; adjacent/mixed cloud, snow and shadow bits clear")
        return {"input":str(path),"output":str(out),"valid_pixels":int(valid.sum()),"total_pixels":int(valid.size)}

def process_ecostress_lste(lst_path,qc_path,cloud_path=None,water_path=None,output_dir=None):
    import rasterio
    with rasterio.open(lst_path) as ds:
        raw=ds.read(1); profile=ds.profile.copy(); grid=(ds.width,ds.height,ds.crs,ds.transform); nodata=ds.nodata
    def aligned(path,label):
        with rasterio.open(path) as ds:
            if (ds.width,ds.height,ds.crs,ds.transform)!=grid:
                raise ValueError(f"ECOSTRESS {label} raster is not aligned to the LST grid")
            return ds.read(1)
    qc=aligned(qc_path,"QC")
    if nodata is not None: raw=np.where(raw==nodata,np.nan,raw)
    cloud=water=None
    if cloud_path: cloud=aligned(cloud_path,"cloud mask")
    if water_path: water=aligned(water_path,"water mask")
    celsius,valid=ecostress_lste_mask_and_scale(raw,qc,cloud,water)
    profile.update(dtype="float32",nodata=-9999.0,count=1,compress="deflate")
    out=Path(output_dir or OUT)/(Path(lst_path).stem+"_LST_QA_COG_v2.tif")
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.is_file():
        try:
            with rasterio.open(out) as existing:
                if existing.count == 1 and existing.crs and existing.width and existing.height:
                    return {"input":str(lst_path),"output":str(out),"valid_pixels":int(np.count_nonzero(existing.read(1)!=existing.nodata)),
                        "total_pixels":existing.width*existing.height,"data_status":"cached"}
        except Exception:
            pass
    with rasterio.open(out,"w",**profile) as dst:
        dst.write(np.where(valid,celsius,-9999).astype("float32"),1)
        dst.update_tags(1,units="degree_C",scale_applied="source tiled COG is float Kelvin; subtract 273.15",
                        QA_rule="V002 mandatory QC bits 1:0 == 00; cloud and water masks == 0 when supplied")
    return {"input":str(lst_path),"output":str(out),"valid_pixels":int(valid.sum()),"total_pixels":int(valid.size)}


def process_smap(path):
    import h5py, rasterio
    from rasterio.transform import from_origin
    from rasterio.crs import CRS
    outputs={}
    # SPL3SMP_E V006 global grid: 1624 rows x 3856 cols, 9024.31 m cells.
    # Upper-left coordinates in the guide refer to pixel centres.
    cell=9024.31
    ulx_center=-17367530.45
    uly_center=7314540.83
    transform=from_origin(ulx_center-cell/2,uly_center+cell/2,cell,cell)
    with h5py.File(path,"r") as h:
        for period in ("AM","PM"):
            group_name=f"Soil_Moisture_Retrieval_Data_{period}"
            if group_name not in h:
                outputs[period]={"status":"SKIPPED","reason":f"Missing HDF5 group {group_name}"}
                continue
            g=h[group_name]
            # Generic pointer datasets refer to the baseline DCA algorithm.
            sm_key="soil_moisture" if "soil_moisture" in g else ("soil_moisture_dca" if "soil_moisture_dca" in g else None)
            qa_key="retrieval_quality_flag" if "retrieval_quality_flag" in g else ("retrieval_quality_flag_dca" if "retrieval_quality_flag_dca" in g else None)
            if not sm_key or not qa_key:
                outputs[period]={"status":"SKIPPED","reason":f"Missing DCA soil-moisture/QA fields in {group_name}",
                                 "fields":list(g.keys())}
                continue
            sm=g[sm_key][...].astype("float32")
            q=g[qa_key][...]
            valid=smap_valid_mask(sm,q)
            # Remove documented fill values and any out-of-range retrievals.
            valid &= (sm!=-9999.0)
            if sm.shape!=(1624,3856):
                outputs[period]={"status":"SKIPPED","reason":f"Unexpected global grid shape {sm.shape}; expected (1624,3856). Do not apply global affine to a different shape."}
                continue
            cleaned=np.where(valid,sm,-9999.0).astype("float32")
            out=OUT/(Path(path).stem+f"_{period}_SM_QA.tif")
            profile={"driver":"GTiff","height":cleaned.shape[0],"width":cleaned.shape[1],
                     "count":1,"dtype":"float32","crs":CRS.from_epsg(6933),
                     "transform":transform,"nodata":-9999.0,"compress":"deflate"}
            with rasterio.open(out,"w",**profile) as dst:
                dst.write(cleaned,1)
                dst.update_tags(1,units="m3 m-3",source_variable=sm_key,
                    qa_variable=qa_key,qa_rule="retrieval_quality_flag bits 0,1,2 all zero; valid soil moisture 0..1",
                    grid="EASE-Grid 2.0 Global EPSG:6933; 9024.31 m")
            outputs[period]={"status":"PROCESSED","input":str(path),"output":str(out),
                "soil_variable":sm_key,"qa_variable":qa_key,"valid_pixels":int(valid.sum()),
                "total_pixels":int(valid.size),"crs":"EPSG:6933"}
    summary={"source":str(path),"periods":outputs,
             "note":"The EASE-Grid affine is only applied to full-size global grid arrays of 1624x3856. Polar or subset arrays are rejected."}
    sidecar=OUT/(Path(path).stem+"_SMAP_processing.json")
    sidecar.write_text(json.dumps(summary,indent=2),encoding="utf-8")
    return summary

def process_ecostress_jet(etdaily_path,cloud_path=None,water_path=None,output_dir=None):
    import rasterio
    with rasterio.open(etdaily_path) as ds:
        arr=ds.read(1).astype("float32")
        profile=ds.profile.copy()
        units=ds.tags(1).get("units") or ds.tags().get("units") or "mm/day"
        grid=(ds.width,ds.height,ds.crs,ds.transform); nodata=ds.nodata
    valid=np.isfinite(arr)
    if nodata is not None: valid &= arr!=nodata
    cloud=water=None
    if cloud_path:
        with rasterio.open(cloud_path) as ds:
            if (ds.width,ds.height,ds.crs,ds.transform)!=grid: raise ValueError("ECOSTRESS cloud mask raster is not aligned to the ET grid")
            cloud=ds.read(1)
        valid &= (cloud==0)
    if water_path:
        with rasterio.open(water_path) as ds:
            if (ds.width,ds.height,ds.crs,ds.transform)!=grid: raise ValueError("ECOSTRESS water mask raster is not aligned to the ET grid")
            water=ds.read(1)
        valid &= (water==0)
    profile.update(dtype="float32",nodata=-9999.0,count=1,compress="deflate")
    out=Path(output_dir or OUT)/(Path(etdaily_path).stem+"_JET_QA_v3.tif")
    out.parent.mkdir(parents=True,exist_ok=True)
    if out.is_file():
        try:
            with rasterio.open(out) as existing:
                if existing.count == 1 and existing.crs and existing.width and existing.height:
                    return {"input":str(etdaily_path),"output":str(out),"units":units,
                        "valid_pixels":int(np.count_nonzero(existing.read(1)!=existing.nodata)),
                        "total_pixels":existing.width*existing.height,"data_status":"cached"}
        except Exception:
            pass
    with rasterio.open(out,"w",**profile) as dst:
        dst.write(np.where(valid,arr,-9999.0).astype("float32"),1)
        dst.update_tags(1,units=units,units_source="ECOSTRESS ECO_L3T_JET V002 ETdaily product definition when source COG omits the tag",
            qa_rule="finite values; cloud mask == 0; water mask == 0 where provided",
            warning="Preserve product-provided units; do not assume mm/day without checking matching product guide.")
    return {"input":str(etdaily_path),"output":str(out),"units":units,
            "valid_pixels":int(valid.sum()),"total_pixels":int(valid.size)}


def aggregate_same_grid(input_dir, pattern, output_name, operation="mean"):
    """Aggregate QA rasters only when all grids match exactly; never silently resample."""
    import rasterio
    files=sorted(Path(input_dir).glob(pattern))
    if not files: raise FileNotFoundError(f"No files match {Path(input_dir)/pattern}")
    with rasterio.open(files[0]) as first:
        profile=first.profile.copy()
        ref=(first.width,first.height,first.transform,first.crs)
    total=None; count=None
    for f in files:
        with rasterio.open(f) as ds:
            grid=(ds.width,ds.height,ds.transform,ds.crs)
            if grid!=ref:
                raise ValueError(f"Grid mismatch in {f}; group/mosaic by tile and reproject explicitly before aggregation.")
            a=ds.read(1).astype("float32")
            valid=np.isfinite(a)
            if ds.nodata is not None: valid &= (a!=ds.nodata)
            if total is None:
                total=np.zeros(a.shape,dtype="float64"); count=np.zeros(a.shape,dtype="uint16")
            total[valid]+=a[valid]; count[valid]+=1
    if operation=="sum": result=total
    elif operation=="mean": result=np.divide(total,count,out=np.full(total.shape,np.nan),where=count>0)
    else: raise ValueError("operation must be mean or sum")
    profile.update(dtype="float32",nodata=-9999.0,count=1,compress="deflate")
    out=OUT/output_name
    with rasterio.open(out,"w",**profile) as dst:
        dst.write(np.where(count>0,result,-9999).astype("float32"),1)
        dst.update_tags(1,aggregation=operation,input_files=len(files),
                        note="Same-grid-only aggregation; missing pixels excluded.")
    return {"output":str(out),"input_files":len(files),"operation":operation,
            "valid_pixels":int((count>0).sum())}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--product",choices=["gpm","modis","smap","ecostress-lste","ecostress-jet","aggregate"],required=True)
    p.add_argument("--input",required=True)
    p.add_argument("--pattern",default="*_GPM_QA.tif")
    p.add_argument("--output-name",default="seasonal_precipitation_sum.tif")
    p.add_argument("--operation",choices=["mean","sum"],default="mean")
    p.add_argument("--qc")
    p.add_argument("--cloud")
    p.add_argument("--water")
    a=p.parse_args()
    if a.product=="aggregate":
        result=aggregate_same_grid(a.input,a.pattern,a.output_name,a.operation)
    elif a.product=="gpm": result=process_gpm(a.input)
    elif a.product=="modis": result=process_modis(a.input)
    elif a.product=="smap": result=process_smap(a.input)
    elif a.product=="ecostress-lste":
        if not a.qc: p.error("--qc is required for ECOSTRESS LSTE")
        result=process_ecostress_lste(a.input,a.qc,a.cloud,a.water)
    else:
        result=process_ecostress_jet(a.input,a.cloud,a.water)
    products=json.loads((ROOT/"data/earthdata_products.json").read_text(encoding="utf-8"))["products"]
    key={"gpm":"gpm","modis":"modis","smap":"smap","ecostress-lste":"ecostress_lst","ecostress-jet":"ecostress_et"}.get(a.product)
    manifest={"product_key":key or "derived_aggregation",
              "product":products.get(key,{}).get("short_name") if key else None,
              "version":products.get(key,{}).get("version") if key else None,
              "input":str(Path(a.input).resolve()),"processed_at_utc":__import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(),
              "processing_result":result,
              "source_status":"processed_local_granule",
              "note":"Processing metadata records the input and catalogue version; inspect product documentation and QA companion before treating output as decision evidence."}
    manifest_path=OUT/(Path(a.input).stem+f"_{a.product}_manifest.json")
    manifest_path.write_text(json.dumps(manifest,indent=2,default=str),encoding="utf-8")
    result["manifest"]=str(manifest_path)
    print(json.dumps(result,indent=2))

if __name__=="__main__": main()
