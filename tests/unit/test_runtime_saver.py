"""checkpointer 降级合约（P0-7 卡③缺口补齐）：MySQL 不可用 → InMemorySaver 回退。

对应 docs/agents.md 故障场景映射表"MySQL 不可用降级行为"一行——此前生产代码
（runtime._build_saver / review_service.start_review 的 HIL 守卫）存在但无任何
测试覆盖，面试口径"每场景有测试名或缺口已补"由此补上。

不打真库：MySQLCheckpointSaver 的构造/装配用 monkeypatch 模拟成败两态；
HIL 守卫在 review_service.start_review 的派发层验证（Celery 探测与 executor 均打桩）。
"""

from __future__ import annotations

import src.core.agents.runtime as runtime
import src.services.review_service as review_service
from langgraph.checkpoint.memory import InMemorySaver


class _BrokenSaver:
    """模拟 DB 不可用：构造即抛（真实场景是 MySQL 连接失败）。"""

    def __init__(self) -> None:
        raise RuntimeError("mysql down")


class _FakePersistentSaver:
    def __init__(self) -> None:
        self.setup_called = False

    def setup(self) -> None:
        self.setup_called = True


def test_build_saver_falls_back_to_inmemory_when_mysql_unavailable(monkeypatch):
    monkeypatch.setattr(
        "src.infrastructure.database.langgraph_saver.MySQLCheckpointSaver", _BrokenSaver
    )
    saver, persistent = runtime._build_saver()
    assert isinstance(saver, InMemorySaver)
    assert persistent is False


def test_build_saver_uses_persistent_mysql_saver_when_available(monkeypatch):
    monkeypatch.setattr(
        "src.infrastructure.database.langgraph_saver.MySQLCheckpointSaver",
        _FakePersistentSaver,
    )
    saver, persistent = runtime._build_saver()
    assert isinstance(saver, _FakePersistentSaver) and saver.setup_called
    assert persistent is True


class _RecorderExecutor:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []

    def submit(self, fn, *args, **kwargs):
        self.submitted.append((fn, args))


def test_start_review_forces_thread_pool_when_saver_not_persistent(monkeypatch):
    """HIL 任务 + checkpointer 非持久 → 不入 Celery，强制线程池（resume 同进程）。"""
    from src.infrastructure.queue import celery_app as celery_app_module

    sent: list[tuple] = []
    monkeypatch.setattr(review_service, "_use_celery", lambda: True)
    monkeypatch.setattr(review_service, "_task_profile", lambda task_id: "standard")
    monkeypatch.setattr(review_service, "_human_review_enabled", lambda: True)
    monkeypatch.setattr(
        review_service, "resolve_human_review", lambda profile, enabled: True
    )
    monkeypatch.setattr(review_service, "saver_is_persistent", lambda: False)
    executor = _RecorderExecutor()
    monkeypatch.setattr(review_service, "_executor", executor)
    monkeypatch.setattr(
        celery_app_module.celery_app, "send_task", lambda *a, **k: sent.append(a)
    )

    review_service.start_review(task_id=1)

    assert not sent, "非持久 checkpointer 下 HIL 任务不得投递 Celery（无法跨进程 resume）"
    assert executor.submitted and executor.submitted[0][0] is review_service.execute_review


def test_start_review_enqueues_celery_when_saver_persistent(monkeypatch):
    """HIL 任务 + 持久 checkpointer → 正常入队 Celery（对照组，锁住守卫只拦回退态）。"""
    from src.infrastructure.queue import celery_app as celery_app_module

    sent: list[tuple] = []
    monkeypatch.setattr(review_service, "_use_celery", lambda: True)
    monkeypatch.setattr(review_service, "_task_profile", lambda task_id: "standard")
    monkeypatch.setattr(review_service, "_human_review_enabled", lambda: True)
    monkeypatch.setattr(
        review_service, "resolve_human_review", lambda profile, enabled: True
    )
    monkeypatch.setattr(review_service, "saver_is_persistent", lambda: True)
    executor = _RecorderExecutor()
    monkeypatch.setattr(review_service, "_executor", executor)
    monkeypatch.setattr(
        celery_app_module.celery_app, "send_task", lambda *a, **k: sent.append(a)
    )

    review_service.start_review(task_id=2)

    assert sent, "持久 checkpointer 下 HIL 任务应投递 Celery 队列"
    assert sent[0][0] == "review.run_review"
    assert not executor.submitted
