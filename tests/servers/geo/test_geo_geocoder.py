from __future__ import annotations

import pytest

from commonwealth.domains.geo import resolve_address


@pytest.mark.asyncio
async def test_resolve_address_replays_vgin_geocoder_and_resolves_jurisdiction(cw_ctx):
    env = await resolve_address(cw_ctx, "12000 Government Center Pkwy, Fairfax, VA")
    assert env.coverage.registry.value == "covered"
    assert env.coverage.result.value == "hit"
    assert env.provenance[0].source_id == "va-vgin-address-geocoder"
    cand = env.data["candidates"][0]
    assert cand["score"] >= 90
    assert cand["evidence_ref"] == "evidence_01"
    assert cand["jurisdiction_resolution"]["resolved"]["id"] == "va:fairfax-county"
    assert "source_ref" in cand


@pytest.mark.asyncio
async def test_low_score_address_candidate_is_a_searched_empty(cw_ctx):
    class LowScore:
        async def fetch_json(self, url, params):
            return {"candidates": [{"address": "NOPE", "score": 20, "location": {"x": -77.0, "y": 38.0}, "attributes": {"Match_addr": "NOPE"}}]}
    from tests.conftest import build_ctx
    ctx = build_ctx(geocoder_fetcher=LowScore())
    env = await resolve_address(ctx, "not a real address")
    assert env.coverage.registry.value == "covered"
    assert env.coverage.result.value == "empty"
    assert env.data["candidates"] == []
