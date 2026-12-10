"""Picking alias module for the 领箱点验 feature.

Canonical implementation: :mod:`domain.pickup`.
"""
from domain import pickup as _core
from domain.pickup import *  # noqa: F401,F403

claim = _core.claim
apply = _core.apply
pickup_boxes = _core.pickup_boxes
inspect = _core.inspect
pending_count = _core.pending_count
roster_view = _core.roster_view
register_box = _core.register_box
sync_roster = _core.sync_roster
