"""Alias module for the 领箱点验 feature (box pickup & verification).

Canonical implementation: :mod:`domain.pickup`.
"""
from domain.pickup import *  # noqa: F401,F403
from domain.pickup import (  # noqa: F401
    apply,
    available,
    claim,
    claim_boxes,
    count_pending,
    current_shift,
    inspect,
    inspect_pickup,
    list_pending_boxes,
    list_pickups,
    pending_count,
    pending_list,
    register_box,
    roster_view,
    resolve_material,
    shift_key_of,
    sync_roster,
)
