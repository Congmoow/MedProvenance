"""在独立任务队列执行影像质检。"""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor

from temporalio.client import Client
from temporalio.worker import Worker

from .config import ImagingWorkerConfig
from .deep_qc import inspect_activity


async def run() -> None:
    config = ImagingWorkerConfig.from_env()
    client = await Client.connect(config.temporal_host, namespace=config.temporal_namespace)
    with ThreadPoolExecutor(max_workers=config.max_concurrent_activities) as executor:
        worker = Worker(
            client,
            task_queue=config.qc_task_queue,
            activity_executor=executor,
            activities=[inspect_activity],
            max_concurrent_activities=config.max_concurrent_activities,
        )
        await worker.run()


if __name__ == "__main__":
    asyncio.run(run())
