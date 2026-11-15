"""NASA POWER adapter implementing the shared EnvironmentalSource contract."""
from datetime import datetime
from nasa.power import fetch_daily
from sources.base import EnvironmentalSource, SourceResult

class PowerSource(EnvironmentalSource):
    name = "NASA POWER"

    def fetch(self, *, geometry=None, latitude=None, longitude=None, start=None, end=None) -> SourceResult:
        if latitude is None or longitude is None:
            raise ValueError("NASA POWER point adapter requires latitude and longitude; use district grid aggregation for polygons")
        if start is None or end is None:
            raise ValueError("start and end dates are required")
        payload=fetch_daily(float(latitude),float(longitude),str(start),str(end))
        params=payload["properties"]["parameter"]
        return SourceResult(source=self.name,product="Daily Point API",retrieved_at=datetime.utcnow().isoformat()+"Z",
            start_date=str(start),end_date=str(end),
            units={"T2M":"°C","T2M_MAX":"°C","T2M_MIN":"°C","PRECTOTCORR":"mm/day","RH2M":"%","WS2M":"m/s","ALLSKY_SFC_SW_DWN":"MJ/m²/day"},
            observations=params,notes=["Point observations; not a district polygon mean.","NASA POWER values are gridded estimates, not local station measurements."])
