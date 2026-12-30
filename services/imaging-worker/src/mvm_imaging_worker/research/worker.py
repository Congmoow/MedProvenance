"""按已登记运行调度和接回结果。注册实验、写版本和认领产物仍通过业务 API。"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from temporalio import activity
from temporalio.client import Client, WorkflowHandle
from temporalio.common import WorkflowIDReusePolicy
from temporalio.exceptions import ApplicationError, WorkflowAlreadyStartedError
from temporalio.worker import Worker

from medprovenance_sdk.proof import identifier, require

from ..config import ImagingWorkerConfig
from .admission import Source
from .engine import MAX_BYTES, ProcessingError, read_config, sha
from .workflow import ResearchWorkflow


@dataclass(frozen=True)
class Job:
    source: Source
    config: Path
    staging: Path

    @property
    def result_path(self) -> Path:
        return self.staging / (self.source.admission.run_id + ".nii")

    def publish(self, data: bytes) -> None:
        # 同一文件系统上以完整文件原子发布。即使写入后丢失回执，也不覆盖先前的产物。
        with ExitStack() as cleanup:
            with NamedTemporaryFile(dir=self.staging, delete=False) as temp:
                name = Path(temp.name)
                cleanup.callback(name.unlink, missing_ok=True)
                temp.write(data)
                temp.flush()
                os.fsync(temp.fileno())
            try:
                os.link(name, self.result_path)
            except FileExistsError:
                if self._read() != data:
                    raise ProcessingError("RESULT_CONFLICT") from None

    def _read(self) -> bytes:
        require(not self.result_path.is_symlink())
        with self.result_path.open("rb") as handle:
            data = handle.read(MAX_BYTES + 1)
        require(352 <= len(data) <= MAX_BYTES)
        return data

    def collect(self, receipt: dict) -> bytes:
        self.source.authorize()
        data = self._read()
        require(receipt == {"sha256": sha(data), "size_bytes": len(data)})
        return data

    def execute(self) -> dict:
        self.source.authorize()
        recipe = self.source.admission.recipe
        config = read_config(self.config, recipe.config_digest)
        _checkpoint()
        source = self.source.read()
        _checkpoint()
        result = recipe.crop(config, source)
        self.source.authorize()
        _checkpoint()
        self.publish(result)
        return {"sha256": sha(result), "size_bytes": len(result)}


def _checkpoint() -> None:
    if activity.in_activity():
        activity.heartbeat()
        if activity.is_cancelled():
            raise ProcessingError("CANCELLED")


class Activities:
    def __init__(self, resolve: Callable[[str], Job]):
        self.resolve = resolve

    @activity.defn(name="ProcessResearchCropV1")
    def crop(self, run_id: str) -> dict:
        try:
            info = activity.info()
            job = self.resolve(identifier(run_id))
            grant = job.source.admission
            require(grant.run_id == run_id and info.workflow_id == grant.workflow_id)
            require(info.workflow_type == "ResearchCropV1")
            return job.execute()
        except ProcessingError as exc:
            code = str(exc)
        except PermissionError:
            code = "ACCESS_DENIED"
        except OSError:
            code = "RETRY_IO"
        except (KeyError, ValueError, TypeError):
            code = "RUN_BINDING_MISMATCH"
        except Exception:
            code = "PROCESSOR_FAILURE"
        # 队列历史可能保留很久，禁止透传底层异常、访问凭据和主机路径。
        raise ApplicationError(code, type=code, non_retryable=code != "RETRY_IO") from None


def _queue(config: ImagingWorkerConfig) -> str:
    queue = config.research_task_queue
    require(bool(queue.strip()) and queue not in {config.qc_task_queue, "mvm-default"})
    return queue


@asynccontextmanager
async def serve(
    client: Client, config: ImagingWorkerConfig, resolve: Callable[[str], Job]
) -> AsyncIterator[None]:
    with ThreadPoolExecutor(max_workers=1) as pool:
        async with Worker(
            client,
            task_queue=_queue(config),
            workflows=[ResearchWorkflow],
            activities=[Activities(resolve).crop],
            activity_executor=pool,
            max_concurrent_activities=1,
        ):
            yield


async def dispatch(client: Client, config: ImagingWorkerConfig, job: Job) -> WorkflowHandle:
    queue = _queue(config)
    await asyncio.to_thread(job.source.authorize)
    grant = job.source.admission
    try:
        return await client.start_workflow(
            ResearchWorkflow.run,
            grant.run_id,
            id=grant.workflow_id,
            task_queue=queue,
            id_reuse_policy=WorkflowIDReusePolicy.REJECT_DUPLICATE,
            execution_timeout=timedelta(minutes=18),
        )
    except WorkflowAlreadyStartedError:
        return client.get_workflow_handle(grant.workflow_id, result_type=dict)
