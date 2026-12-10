"""Checkout surface for shift box-pair pickup（班次成对出库）。

Canonical implementation: :mod:`domain.pickup`.
"""
from domain.pickup import *  # noqa: F401,F403
from domain.pickup import (  # noqa: F401
    apply,
    available,
    claim,
    checkout,
    checkout_boxes,
    count_pending,
    inspect,
    pending_count,
    pending_list,
    register_box,
    roster_view,
    sync_roster,
)
