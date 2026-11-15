"""CRS-aware raster sampling and district zonal summaries."""
from pathlib import Path
import numpy as np
import rasterio
from rasterio.warp import transform
from rasterio.mask import mask

def sample_point(path, longitude: float, latitude: float, band: int = 1):
    if not path or not Path(path).exists(): return None
    with rasterio.open(path) as ds:
        if ds.crs is None: raise ValueError(f"Raster has no CRS: {path}")
        xs,ys=transform("EPSG:4326",ds.crs,[longitude],[latitude])
        val=next(ds.sample([(xs[0],ys[0])],indexes=band))[0]
        if ds.nodata is not None and val==ds.nodata: return None
        return float(val)

def zonal_summary(path, geometry_geojson, band=1, all_touched=False):
    """Mean/median/std/count from a raster clipped to an EPSG:4326 GeoJSON geometry."""
    if not path or not Path(path).exists(): return None
    with rasterio.open(path) as ds:
        if ds.crs is None: raise ValueError(f"Raster has no CRS: {path}")
        from rasterio.warp import transform_geom
        geom=transform_geom("EPSG:4326",ds.crs,geometry_geojson,precision=6)
        arr, _ = mask(ds,[geom],crop=True,all_touched=all_touched,filled=False,indexes=band)
        data=np.ma.asarray(arr).compressed().astype("float64")
        if ds.nodata is not None: data=data[data!=ds.nodata]
        data=data[np.isfinite(data)]
        if not len(data): return {"count":0,"mean":None,"median":None,"std":None}
        return {"count":int(len(data)),"mean":float(np.mean(data)),
                "median":float(np.median(data)),"std":float(np.std(data)),
                "crs":str(ds.crs),"units":ds.tags(band).get("units")}

def raster_metadata(path):
    with rasterio.open(path) as ds:
        return {"path":str(path),"crs":str(ds.crs),"bounds":list(ds.bounds),
                "width":ds.width,"height":ds.height,"bands":ds.count,
                "nodata":ds.nodata,"dtype":ds.dtypes}
