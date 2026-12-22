"""Failure-callback regression, run inside the real Airflow image (Airflow is not in the dev venv).

Loads the real DAGs through DagBag and fires on_failure_callback through the Task SDK's own
runner (_run_task_state_change_callbacks) with a fake TaskInstance and a stubbed Telegram sender.
A mapped task once kept the bare `notify_failure` function from DEFAULT_ARGS; the SDK iterates
the value, raised TypeError, and no alert was sent. Nothing leaves the container.

    docker run --rm --network none -v "$PWD:/work:ro" -w /work \
      -e PYTHONPATH=/work/src:/work/dags -e SEC_USER_AGENT=diagnostic \
      -e AIRFLOW__CORE__LOAD_EXAMPLES=false --entrypoint python \
      eventalpha-airflow:test scripts/check_airflow_failure_callbacks.py

Limits: the TaskInstance is an intentional SimpleNamespace no-send seam, and the callback is
fired through the SDK routine that raised TypeError in production, not a full worker process;
there is no end-to-end check of a real worker failing a task yet.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

DAGS = Path(__file__).resolve().parent.parent / "dags"


def load_dagbag():
    try:
        from airflow.dag_processing.dagbag import DagBag
    except ImportError:
        from airflow.models.dagbag import DagBag
    # Airflow 3.x DagBag rejects include_examples; examples are off via AIRFLOW__CORE__LOAD_EXAMPLES.
    bag = DagBag(str(DAGS))
    if bag.import_errors:
        raise SystemExit(f"DAG import errors: {bag.import_errors}")
    return bag


def fire(task, dag_id: str, map_index: int, sent: list) -> None:
    import structlog
    from airflow.sdk.execution_time.task_runner import _run_task_state_change_callbacks

    ti = SimpleNamespace(dag_id=dag_id, task_id=task.task_id, map_index=map_index, try_number=3)
    context = {"ti": ti, "task_instance": ti, "exception": RuntimeError("boom"), "run_id": "manual__check"}
    before = len(sent)
    _run_task_state_change_callbacks(task, "on_failure_callback", context, structlog.get_logger())
    calls = sent[before:]
    assert len(calls) == 1, f"{dag_id}.{task.task_id}: expected one alert, got {len(calls)}"
    text, ops = calls[0]
    assert ops is True, "failure alerts must go to the ops chat"
    assert task.task_id in text and (map_index < 0 or f"[{map_index}]" in text), text


def main() -> int:
    bag = load_dagbag()
    import eventalpha_common  # the module DagBag imported for the DAG files

    from eventalpha import alerts

    sent: list[tuple[str, bool]] = []
    # Stub the sender and settings: no Telegram, no credentials.
    alerts.send_telegram = lambda settings, text, ops=False: sent.append((text, ops)) or True
    eventalpha_common.settings = lambda: SimpleNamespace()
    notify = eventalpha_common.notify_failure

    # 1. Every task in every DAG (mapped or not) registers notify_failure as a list.
    for dag_id, dag in sorted(bag.dags.items()):
        for task in dag.tasks:
            callbacks = task.on_failure_callback
            assert isinstance(callbacks, list) and notify in callbacks, f"{dag_id}.{task.task_id}: {callbacks!r}"

    # 2. The actual SDK runner fires it exactly once for the mapped collect and the unmapped plan.
    dag = bag.dags["market_move_bars"]  # parsed in-process; no metadata-DB lookup
    plan, collect = dag.get_task("plan"), dag.get_task("collect")
    # Airflow 3.x parses a mapped @task as DecoratedMappedOperator, a MappedOperator subclass.
    assert "MappedOperator" in {c.__name__ for c in type(collect).__mro__}, type(collect)
    fire(plan, dag.dag_id, -1, sent)
    fire(collect, dag.dag_id, 0, sent)  # as parsed (MappedOperator)
    # As unmapped at run time; a decorated task resolves its mapped args under "op_kwargs"
    # (DecoratedMappedOperator._get_unmap_kwargs in the pinned image).
    fire(collect.unmap({"op_kwargs": {"symbols": ["AAPL"]}}), dag.dag_id, 0, sent)

    # 3. No-send regression: a bare function (the old DEFAULT_ARGS value) is iterated by the SDK,
    # raises TypeError and sends nothing. Keeps the original failure mode documented.
    before = len(sent)
    try:
        fire(SimpleNamespace(task_id="collect", on_failure_callback=notify), dag.dag_id, 0, sent)
    except TypeError:
        pass
    else:
        raise AssertionError("SDK no longer iterates callbacks; revisit this check")
    assert len(sent) == before, "bare-function callback unexpectedly sent an alert"

    print(f"ok: {sum(len(d.tasks) for d in bag.dags.values())} tasks in {len(bag.dags)} DAGs; {len(sent)} alerts")
    return 0


if __name__ == "__main__":
    sys.exit(main())
