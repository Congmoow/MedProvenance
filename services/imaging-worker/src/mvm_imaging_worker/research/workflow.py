"""队列中只有实验运行标识和裁剪结果摘要，不携带主机路径、影像或访问令牌。"""

from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@workflow.defn(name="ResearchCropV1")
class ResearchWorkflow:
    @workflow.run
    async def run(self, run_id: str) -> dict:
        return await workflow.execute_activity(
            "ProcessResearchCropV1",
            run_id,
            result_type=dict,
            start_to_close_timeout=timedelta(minutes=4),
            heartbeat_timeout=timedelta(minutes=3),
            schedule_to_close_timeout=timedelta(minutes=14),
            retry_policy=RetryPolicy(initial_interval=timedelta(seconds=1), maximum_attempts=3),
        )
