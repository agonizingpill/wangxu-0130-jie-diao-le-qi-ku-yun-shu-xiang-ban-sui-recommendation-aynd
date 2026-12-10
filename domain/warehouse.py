"""Warehouse keeper surface for 领箱点验（库管领箱点验）。

Canonical implementation: :mod:`domain.pickup`.
"""
from domain.pickup import *  # noqa: F401,F403
from domain.pickup import (  # noqa: F401
    apply,
    available,
    claim,
    claim_boxes,
    count_pending,
    inspect,
    pending_count,
    pending_list,
    register_box,
    roster_view,
    sync_roster,
)
