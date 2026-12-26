"""Runtime configuration for mvm-imaging-qc and mvm-research-pipeline worker."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class ImagingWorkerConfig:
    temporal_host: str = "127.0.0.1:7233"
    temporal_namespace: str = "default"
    qc_task_queue: str = "mvm-imaging-qc"
    research_task_queue: str = "mvm-research-pipeline"
    max_concurrent_activities: int = 4

    @classmethod
    def from_env(cls) -> ImagingWorkerConfig:
        return cls(
            temporal_host=os.environ.get("MVM_TEMPORAL_HOST", "127.0.0.1:7233"),
            temporal_namespace=os.environ.get("MVM_TEMPORAL_NAMESPACE", "default"),
            qc_task_queue=os.environ.get("MVM_IMAGING_QC_QUEUE", "mvm-imaging-qc"),
            research_task_queue=os.environ.get(
                "MVM_RESEARCH_PIPELINE_QUEUE", "mvm-research-pipeline"
            ),
            max_concurrent_activities=int(
                os.environ.get("MVM_IMAGING_WORKER_CONCURRENCY", "4")
            ),
        )
