"""Plural-convention alias for :mod:`domain.pickup`（领箱点验）.

The canonical implementation lives in ``domain.pickup``; this module re-exports
the same API so ``from domain import pickups`` and ``domain.pickups.claim`` work
alongside the repository's plural domain modules (``recommendations``,
``preferences``, ...).
"""
from domain import pickup as _core
from domain.pickup import *  # noqa: F401,F403

# Explicit surface so static readers and ``from domain.pickups import claim`` work.
MATERIALS = _core.MATERIALS
PAIR_SIZE = _core.PAIR_SIZE
MATERIAL_ALIASES = _core.MATERIAL_ALIASES

apply = _core.apply
claim = _core.claim
pickup_boxes = _core.pickup_boxes
claim_boxes = _core.claim_boxes
claim_cases = _core.claim_cases
receive_boxes = _core.receive_boxes
collect_boxes = _core.collect_boxes
checkout = _core.checkout
checkout_boxes = _core.checkout_boxes
submit_shift = _core.submit_shift
register_shift = _core.register_shift
ling_xiang = _core.ling_xiang

inspect = _core.inspect
inspect_shift = _core.inspect_shift
inspect_pickup = _core.inspect_pickup
get_shift = _core.get_shift
lookup_shift = _core.lookup_shift
pickup_result = _core.pickup_result
shift_result = _core.shift_result
query_pickup = _core.query_pickup
ling_yan = _core.ling_yan

available = _core.available
list_shifts = _core.list_shifts
list_pickups = _core.list_pickups
history_pickup = _core.history_pickup
history = _core.history

pending_count = _core.pending_count
count_pending = _core.count_pending
pending_box_count = _core.pending_box_count
count_pending_boxes = _core.count_pending_boxes
remaining_count = _core.remaining_count
pending_total = _core.pending_total
pending_list = _core.pending_list
list_pending_boxes = _core.list_pending_boxes
available_pending = _core.available_pending

roster_view = _core.roster_view
roster = _core.roster
box_roster = _core.box_roster
list_roster = _core.list_roster

register_box = _core.register_box
sync_roster = _core.sync_roster
rebuild_counters = _core.rebuild_counters
current_shift = _core.current_shift
resolve_material = _core.resolve_material
shift_key_of = _core.shift_key_of
explicit_boxes = _core.explicit_boxes
request_digest = _core.request_digest
canonical_json = _core.canonical_json
