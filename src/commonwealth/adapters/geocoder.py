"""ArcGIS GeocodeServer adapter for registered address locators."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict

from ..core.errors import InvalidQuery, SourceUnavailable
from ..core.registry import SourceManifest, register_adapter_params
from .base import FetchResult, Fetcher, HttpFetcher, TTLCache, egress_policy_for, shared_cache


class GeocoderParams(BaseModel):
    model_config = ConfigDict(extra="forbid")
    service_url: str
    max_candidates: int = 5
    min_score: int = 85


register_adapter_params("arcgis_geocoder", GeocoderParams)


@dataclass
class GeocodeCandidate:
    address: str
    lon: float
    lat: float
    score: float
    record_id: str
    raw: dict[str, Any]


@dataclass
class GeocodeResult:
    candidates: list[GeocodeCandidate]
    retrieved_at: str
    cache_age_seconds: int
    request_url: str
    from_cache: bool = False

    def payload_hash(self) -> str:
        raw = json.dumps([c.raw for c in self.candidates], sort_keys=True, separators=(",", ":"), default=str)
        return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def _params_of(manifest: SourceManifest) -> GeocoderParams:
    return GeocoderParams.model_validate(manifest.adapter.model_dump(exclude={"type"}))


def _raise_on_error_body(payload: dict, source_id: str) -> None:
    err = payload.get("error")
    if not err:
        return
    code = err.get("code")
    message = err.get("message", "unknown geocoder error")
    if code in (400, 498, 499) or "Invalid" in str(message):
        raise InvalidQuery(f"Geocoder rejected query against {source_id}: {message} (code {code}).")
    raise SourceUnavailable(f"Geocoder error from {source_id}: {message} (code {code}).")


class GeocoderAdapter:
    version = "0.1.0"

    def __init__(self, fetcher: Fetcher | None = None, cache: TTLCache | None = None) -> None:
        self._fetcher = fetcher
        self._cache = cache or shared_cache()

    def _fetcher_for(self, manifest: SourceManifest) -> Fetcher:
        if self._fetcher is not None:
            return self._fetcher
        return HttpFetcher(policy=egress_policy_for(manifest, _params_of(manifest).service_url))

    async def candidates(self, manifest: SourceManifest, address: str) -> GeocodeResult:
        if not address or not address.strip():
            raise InvalidQuery("address must be non-empty")
        params = _params_of(manifest)
        url = params.service_url.rstrip("/") + "/findAddressCandidates"
        req = {
            "f": "json",
            "SingleLine": address,
            "outFields": "Loc_name,Match_addr,Addr_type,City,Subregion,Region,Postal",
            "outSR": "4326",
            "maxLocations": str(params.max_candidates),
        }
        cached = self._cache.get(manifest.id, url, req, manifest.freshness.ttl_hint_seconds)
        result: FetchResult
        if cached is None:
            payload = await self._fetcher_for(manifest).fetch_json(url, req)
            _raise_on_error_body(payload, manifest.id)
            result = self._cache.put(manifest.id, url, req, payload)
        else:
            result = cached
        out = []
        for i, cand in enumerate(result.payload.get("candidates") or []):
            loc = cand.get("location") or {}
            score = cand.get("score") or 0
            if score < params.min_score or loc.get("x") is None or loc.get("y") is None:
                continue
            attrs = cand.get("attributes") or {}
            record_id = attrs.get("Match_addr") or cand.get("address") or f"candidate:{i}"
            out.append(GeocodeCandidate(
                address=str(cand.get("address") or attrs.get("Match_addr") or address),
                lon=float(loc["x"]), lat=float(loc["y"]), score=float(score),
                record_id=str(record_id), raw=cand))
        return GeocodeResult(out, result.retrieved_at, result.cache_age_seconds, url, result.from_cache)
