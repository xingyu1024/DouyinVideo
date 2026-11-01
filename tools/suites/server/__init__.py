# -*- coding: utf-8 -*-
"""本地 API 服务回归场景。"""

from .authors import (
    scenario_author_and_system,
    scenario_author_paging,
    scenario_records_runs,
)
from .boundary import (
    scenario_browser_guards,
    scenario_client_gone,
    scenario_reject_delivery,
    scenario_request_limits,
    scenario_save_root_cache,
    scenario_slot_ceiling,
    scenario_stream_release,
)
from .basic import (
    scenario_auth_and_cors,
    scenario_bootstrap,
    scenario_list,
    scenario_misc,
    scenario_name_rule,
    scenario_path_guard,
    scenario_settings,
)
from .tasks import (
    scenario_cookie_bridge,
    scenario_drain_window,
    scenario_home_queue_batch_and_dedupe,
    scenario_link_queue,
    scenario_observer_throttle,
    scenario_resume_and_end_fields,
    scenario_shutdown,
    scenario_task_and_events,
    scenario_task_queue,
)

__all__ = [
    "scenario_author_and_system",
    "scenario_author_paging",
    "scenario_bootstrap",
    "scenario_browser_guards",
    "scenario_client_gone",
    "scenario_cookie_bridge",
    "scenario_drain_window",
    "scenario_home_queue_batch_and_dedupe",
    "scenario_link_queue",
    "scenario_list",
    "scenario_misc",
    "scenario_name_rule",
    "scenario_observer_throttle",
    "scenario_path_guard",
    "scenario_records_runs",
    "scenario_reject_delivery",
    "scenario_request_limits",
    "scenario_resume_and_end_fields",
    "scenario_save_root_cache",
    "scenario_settings",
    "scenario_shutdown",
    "scenario_slot_ceiling",
    "scenario_stream_release",
    "scenario_task_and_events",
    "scenario_task_queue",
]
