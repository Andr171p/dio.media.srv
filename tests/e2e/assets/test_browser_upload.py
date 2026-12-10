"""Placeholder for Playwright browser → S3 direct upload checks.

Enable when a browser harness and staging CDN/presign endpoints are available.
"""

import pytest

pytestmark = [pytest.mark.e2e, pytest.mark.slow]


@pytest.mark.skip(reason="Playwright browser upload harness is not configured yet")
def test_browser_direct_upload() -> None:
    raise AssertionError("unreachable")
