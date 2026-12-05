"""ChatClient 兼容的桥接客户端：命中结果直接返回，未命中则暂停等宿主 agent。"""
from __future__ import annotations

from pathlib import Path

from .bridge_store import BridgeBudgetExceeded, BridgeStore  # noqa: F401 - re-exported for callers


class BridgePending(Exception):
    """阶段代码应保存检查点并以 waiting-for-agent 退出，不得降级成假结果。"""

    def __init__(self, task_id, run_id):
        self.task_id = task_id
        self.run_id = run_id
        super().__init__("waiting for agent task " + task_id)


class BridgeTaskFailed(Exception):
    def __init__(self, task_id, message):
        self.task_id = task_id
        super().__init__("agent task %s failed: %s" % (task_id, message))


class BridgeClient:
    model = "harness-agent"

    def __init__(self, data_dir, project_id, run_id, call_site,
                 prompt_version="v1", response_schema=None, ttl_seconds=900,
                 max_tasks=64):
        self.store = BridgeStore(data_dir, project_id, run_id, max_tasks=max_tasks)
        self.call_site = call_site
        self.prompt_version = prompt_version
        self.response_schema = response_schema
        self.ttl_seconds = ttl_seconds

    def complete_json(self, system, user, temperature=0.2, max_tokens=4000):
        params = {"temperature": temperature, "maxTokens": max_tokens}
        task_id = self.store.task_id(self.call_site, self.prompt_version,
                                     system, user, self.response_schema, params)
        task = self.store.ensure_task(task_id, self.call_site, self.prompt_version,
                                      system, user, self.response_schema,
                                      ttl_seconds=self.ttl_seconds)
        record = self.store.accepted_result(task_id)
        if record:
            return record["payload"], record.get("usage") or {}
        # 生产者只建任务，不占租约；租约必须由宿主侧 next_task 领取，
        # 否则阶段退出后宿主在租约到期前会拿到 null（A6 实测缺陷 D-A6-01）。
        task = self.store.get_task(task_id)
        if task.get("status") == "failed":
            raise BridgeTaskFailed(task_id, task.get("lastError") or "attempts exhausted")
        if task.get("status") == "expired":
            raise BridgeTaskFailed(task_id, "deadline exceeded")
        raise BridgePending(task_id, self.store.run_id)
