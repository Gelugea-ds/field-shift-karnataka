"""Common interface for Field Shift environmental data sources.

Adapters return normalized observations plus explicit provenance. They must never
silently turn missing or failed measurements into zeroes.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, asdict
from datetime import date
from typing import Any

@dataclass
class SourceResult:
    source: str
    product: str
    retrieved_at: str
    start_date: str | None
    end_date: str | None
    units: dict[str, str]
    observations: Any
    status: str = "success"
    notes: list[str] | None = None

    def to_dict(self):
        return asdict(self)

class EnvironmentalSource(ABC):
    name: str

    @abstractmethod
    def fetch(self, *, geometry=None, latitude=None, longitude=None,
              start: date | str | None = None, end: date | str | None = None) -> SourceResult:
        """Fetch observations for a point or area of interest."""
        raise NotImplementedError
