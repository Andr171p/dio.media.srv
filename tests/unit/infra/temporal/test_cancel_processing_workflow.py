"""cancel_processing_workflow is idempotent for missing/terminal executions."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from temporalio.service import RPCError, RPCStatusCode

from src.infra.temporal.dispatch import cancel_processing_workflow, processing_workflow_id


@pytest.mark.asyncio
async def test_cancel_swallows_not_found() -> None:
    client = MagicMock()
    handle = MagicMock()
    handle.cancel = AsyncMock(side_effect=RPCError("missing", RPCStatusCode.NOT_FOUND, b""))
    client.get_workflow_handle.return_value = handle

    job_id = uuid4()
    await cancel_processing_workflow(job_id, client=client)

    client.get_workflow_handle.assert_called_once_with(processing_workflow_id(job_id))
    handle.cancel.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_swallows_failed_precondition() -> None:
    client = MagicMock()
    handle = MagicMock()
    handle.cancel = AsyncMock(side_effect=RPCError("done", RPCStatusCode.FAILED_PRECONDITION, b""))
    client.get_workflow_handle.return_value = handle

    await cancel_processing_workflow(uuid4(), client=client)
    handle.cancel.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancel_rethrows_other_rpc_errors() -> None:
    client = MagicMock()
    handle = MagicMock()
    handle.cancel = AsyncMock(side_effect=RPCError("boom", RPCStatusCode.INTERNAL, b""))
    client.get_workflow_handle.return_value = handle

    with pytest.raises(RPCError):
        await cancel_processing_workflow(uuid4(), client=client)
