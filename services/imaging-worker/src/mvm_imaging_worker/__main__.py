"""CLI entrypoint for the Python imaging QC / research Temporal worker skeleton."""

from __future__ import annotations

import json
import sys

from .config import ImagingWorkerConfig


def main() -> int:
    cfg = ImagingWorkerConfig.from_env()
    print(
        json.dumps(
            {
                "service": "mvm-imaging-worker",
                "status": "skeleton-ready",
                "temporal_host": cfg.temporal_host,
                "queues": [cfg.qc_task_queue, cfg.research_task_queue],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
