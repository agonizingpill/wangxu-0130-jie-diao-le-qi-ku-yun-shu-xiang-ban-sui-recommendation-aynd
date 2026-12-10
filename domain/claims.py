"""Claim surface for concurrent shift box claims（两班并发领箱）。

Canonical implementation: :mod:`domain.pickup`.
"""
from domain.pickup import *  # noqa: F401,F403
from domain.pickup import (  # noqa: F401
    apply,
    available,
    claim,
    claim_boxes,
    claim_cases,
    count_pending,
    inspect,
    pending_count,
    pending_list,
    register_box,
    roster_view,
    sync_roster,
)
