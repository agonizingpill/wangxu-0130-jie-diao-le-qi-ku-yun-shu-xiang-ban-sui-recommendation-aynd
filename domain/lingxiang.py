"""Pinyin-named alias for the 领箱点验 feature.

Canonical implementation: :mod:`domain.pickup`.
"""
from domain import pickup as _core
from domain.pickup import *  # noqa: F401,F403

claim = _core.claim
apply = _core.apply
ling_xiang = _core.ling_xiang
inspect = _core.inspect
ling_yan = _core.ling_yan
pending_count = _core.pending_count
roster_view = _core.roster_view
register_box = _core.register_box
sync_roster = _core.sync_roster
