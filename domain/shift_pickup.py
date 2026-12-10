"""Shift-pickup alias module（班次领箱点验）.

Canonical implementation: :mod:`domain.pickup`.
"""
from domain import pickup as _core
from domain.pickup import *  # noqa: F401,F403

claim = _core.claim
apply = _core.apply
claim_shift = _core.claim_shift
inspect = _core.inspect
inspect_shift = _core.inspect_shift
pending_count = _core.pending_count
count_pending = _core.count_pending
pending_box_count = _core.pending_box_count
roster_view = _core.roster_view
register_box = _core.register_box
sync_roster = _core.sync_roster
seed_story = _core.seed_story
available = _core.available
