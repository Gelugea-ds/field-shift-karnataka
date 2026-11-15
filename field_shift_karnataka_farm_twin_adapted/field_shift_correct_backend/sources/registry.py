"""Small explicit registry for enabled environmental source adapters."""
from sources.power_source import PowerSource


def enabled_sources():
    return {"nasa_power": PowerSource()}
