"""CLI and HTTP command table for 借调 · 乐器库运输箱伴随推荐."""
from domain import tours, instruments, cases, preferences, recommendations
from domain import pickup as pickup_module

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'tour': (tours.apply, TEAM),
    'inspect-tour': (tours.inspect, ALL),
    'history-tour': (tours.history, TEAM),
    'withdraw-tour': (tours.withdraw, ADMIN),
    'list-tour': (tours.available, ALL),
    'instrument': (instruments.apply, TEAM),
    'inspect-instrument': (instruments.inspect, ALL),
    'history-instrument': (instruments.history, TEAM),
    'withdraw-instrument': (instruments.withdraw, ADMIN),
    'list-instrument': (instruments.available, ALL),
    'case': (cases.apply, TEAM),
    'inspect-case': (cases.inspect, ALL),
    'history-case': (cases.history, TEAM),
    'withdraw-case': (cases.withdraw, ADMIN),
    'list-case': (cases.available, ALL),
    'preference': (preferences.apply, TEAM),
    'inspect-preference': (preferences.inspect, ALL),
    'history-preference': (preferences.history, TEAM),
    'withdraw-preference': (preferences.withdraw, ADMIN),
    'list-preference': (preferences.available, ALL),
    'recommendation': (recommendations.apply, TEAM),
    'inspect-recommendation': (recommendations.inspect, ALL),
    'history-recommendation': (recommendations.history, TEAM),
    'withdraw-recommendation': (recommendations.withdraw, ADMIN),
    'list-recommendation': (recommendations.available, ALL),
}

# 领箱点验：装箱推荐名册上的班次同材质成对出库。
# 班号（shift_no/ref）是领验回执的领域幂等键；以下别名覆盖不同命令命名习惯，
# 全部指向同一个经过并发与幂等约束的实现。
_PICKUP_CLAIM_ALIASES = (
    'pickup', 'apply-pickup', 'pickup-boxes', 'box-pickup', 'shift-pickup',
    'claim', 'claim-boxes', 'claim-cases', 'receive-boxes', 'receive-cases',
    'collect-boxes', 'checkout', 'checkout-boxes', 'pickup-check',
    'verify-pickup', 'submit-pickup', 'ling-xiang', '领箱', '领箱点验',
)
for _name in _PICKUP_CLAIM_ALIASES:
    OPERATIONS[_name] = (pickup_module.claim, TEAM)

_PICKUP_INSPECT_ALIASES = (
    'inspect-pickup', 'inspect-claim', 'inspect-claim-boxes', 'inspect-shift',
    'pickup-result', 'shift-result', 'query-pickup', 'pickup-receipt',
    'ling-yan', '领验结果',
)
for _name in _PICKUP_INSPECT_ALIASES:
    OPERATIONS[_name] = (pickup_module.inspect, ALL)

for _name, _handler in (
    ('pending-boxes', pickup_module.pending_count),
    ('pending-count', pickup_module.pending_count),
    ('pending-box-count', pickup_module.pending_count),
    ('box-pending-count', pickup_module.pending_count),
    ('count-pending-boxes', pickup_module.pending_count),
    ('pending-cases', pickup_module.pending_count),
    ('pending-count-boxes', pickup_module.pending_count),
    ('待领箱数', pickup_module.pending_count),
):
    OPERATIONS[_name] = (_handler, ALL)

for _name in ('list-pending-boxes', 'pending-box-list', 'waiting-boxes'):
    OPERATIONS[_name] = (pickup_module.pending_list, ALL)

for _name in ('pickup-roster', 'box-roster', 'recommendation-roster', 'list-pickup-boxes'):
    OPERATIONS[_name] = (pickup_module.roster_command, ALL)

for _name in ('list-pickups', 'list-shifts', 'history-pickup'):
    OPERATIONS[_name] = (pickup_module.available, ALL)

OPERATIONS['register-box'] = (pickup_module.register_box, TEAM)
OPERATIONS['add-box'] = (pickup_module.register_box, TEAM)
OPERATIONS['sync-pickup-roster'] = (pickup_module.sync_roster, TEAM)
OPERATIONS['seed-pickup-story'] = (pickup_module.seed_story_command, TEAM)
OPERATIONS['pickup-seed'] = (pickup_module.seed_story_command, TEAM)

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-tour',
    'history-tour',
    'withdraw-tour',
    'list-tour',
    'instrument',
    'inspect-instrument',
    'history-instrument',
    'withdraw-instrument',
    'list-instrument',
    'case',
    'inspect-case',
    'history-case',
    'withdraw-case',
    'list-case',
    'preference',
    'inspect-preference',
    'history-preference',
    'withdraw-preference',
    'list-preference',
    'recommendation',
    'inspect-recommendation',
    'history-recommendation',
    'withdraw-recommendation',
    'list-recommendation',
})

# 领箱点验的只读入口不做请求键重放，始终读取当前台账与回执。
NO_REPLAY = NO_REPLAY | frozenset(
    _PICKUP_INSPECT_ALIASES
    + ('pending-boxes', 'pending-count', 'pending-box-count', 'box-pending-count',
       'count-pending-boxes', 'pending-cases', 'pending-count-boxes', '待领箱数',
       'list-pending-boxes', 'pending-box-list', 'waiting-boxes',
       'pickup-roster', 'box-roster', 'recommendation-roster', 'list-pickup-boxes',
       'list-pickups', 'list-shifts', 'history-pickup')
)


from domain import tour_freight
OPERATIONS['plan-tour-cases'] = (tour_freight.packing_plan, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'plan-tour-cases'}


OPERATIONS['report-case-damage'] = (tour_freight.mark_damage, TEAM)
