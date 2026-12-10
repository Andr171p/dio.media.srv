"""P1 stubs: cleanup / deletion lifecycle around processing."""

from __future__ import annotations

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.asyncio
@pytest.mark.skip(reason="P1: source asset deletion vs processing lifecycle")
async def test_delete_source_asset_respects_processing_lifecycle() -> None:
    pass


@pytest.mark.asyncio
@pytest.mark.skip(reason="P1: deleted artifact must not be reused")
async def test_delete_result_artifact_blocks_reuse() -> None:
    pass


@pytest.mark.asyncio
@pytest.mark.skip(reason="P1: temp object cleanup after failure")
async def test_cleanup_after_error_no_unbounded_temp_growth() -> None:
    pass
