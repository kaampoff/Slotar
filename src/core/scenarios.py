"""Выполнение сценариев: последовательность действий «включить»/«выключить»."""
from __future__ import annotations

import time
from typing import Any, Callable

from core.processes import ProcessTracker, app_state, close_app, launch_app


def execute_scenario_actions(
    scenario: dict[str, Any],
    apps_by_id: dict[str, dict[str, Any]],
    tracker: ProcessTracker | None = None,
    delays_enabled: bool = True,
    cancel_check: Callable[[], bool] | None = None,
    on_step: Callable[[int, str], None] | None = None,
) -> dict[str, Any]:
    launched: list[str] = []
    errors: list[str] = []
    executed = 0
    actions = scenario.get("actions") or []
    for index, action in enumerate(actions):
        if cancel_check is not None and cancel_check():
            break
        delay = float(action.get("delay") or 0.0)
        if delays_enabled and delay > 0:
            time.sleep(min(delay, 60.0))
        if cancel_check is not None and cancel_check():
            break
        app = apps_by_id.get(str(action.get("app_id") or ""))
        if app is None:
            errors.append("Приложение из сценария не найдено на главной")
            continue
        name = str(app.get("name") or "Приложение")
        try:
            if action.get("action") == "close":
                if on_step:
                    on_step(index, f"Выключаем «{name}»")
                close_app(app, tracker, soft=True)
            else:
                if on_step:
                    on_step(index, f"Включаем «{name}»")
                state = app_state(app, tracker, use_marker=False)
                if not state.get("running"):
                    launch_app(app, tracker)
                    launched.append(str(app["id"]))
            executed += 1
        except Exception as exc:
            errors.append(f"{name}: {exc}")
    return {"launched": launched, "errors": errors, "executed": executed}
