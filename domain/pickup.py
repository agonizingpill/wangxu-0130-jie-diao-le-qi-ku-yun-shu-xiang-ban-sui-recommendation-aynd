"""领箱点验 · 装箱推荐名册上的班次成对出库。

业务故事与规则对照：

* “在装箱推荐名册领箱点验”——名册来自 ``recommendations_current``（荐单），
  实箱对应 ``cases_current`` 中 ``shell`` 为 ``wood``/``foam`` 的运输箱。
* “同一只箱多开一张荐单就占了头两个名额”——荐单按箱号去重：192 张荐单挂在
  4 只箱上时，名册只有 4 个实箱名额，重复荐单不会让同一只箱占两个配对槽位。
* “两只木箱赶晚车、两只泡棉箱赶早展”——库存为 ``wood``×2、``foam``×2。
* “每班领两只同材质的实箱，凑不成对就不出库”——领取必须恰好两只、同一材质；
  该材质待领不足两只时整笔拒绝，不扣任何箱。
* “两班同时提交不能领走同一只箱”——``BEGIN IMMEDIATE`` 事务 + 条件更新 +
  ``pickup_items.box_ref`` 主键保证并发分配互斥。
* “重试不重复扣箱，凭班号查领验结果，看箱号和当时剩几只”——班号是回执幂等键，
  同班号同请求重放原回执；``inspect`` 返回箱号与领验后的剩余快照。
* “连查 20 次待领箱数，至少 19 次在 5 毫秒内出数”——待领数走部分索引聚合与
  事务内维护的计数表，单次读取为微秒级。

所有处理器遵循本仓库约定：``handler(conn, body, role)``，由
``runtime.dispatch`` 或测试在事务内调用。
"""
from hashlib import sha256
import json
import unicodedata

from runtime.errors import BusinessError

MATERIALS = ("wood", "foam")
PAIR_SIZE = 2

# 材质的常见写法（英文 shell 取值、中文叙述、别名）。
MATERIAL_ALIASES = {
    "wood": "wood",
    "wooden": "wood",
    "timber": "wood",
    "木箱": "wood",
    "木壳": "wood",
    "木质": "wood",
    "木头": "wood",
    "foam": "foam",
    "foamy": "foam",
    "泡棉": "foam",
    "泡棉箱": "foam",
    "泡沫": "foam",
    "海绵": "foam",
}

# 设备/用途叙述到材质的提示：试吊/晚车 -> 木箱；试压/早展 -> 泡棉箱。
DEVICE_HINTS = (
    ("wood", ("wood", "木", "吊", "lift", "crane", "hoist", "rigging",
              "trial-lift", "trial_lift", "试吊", "晚车", "evening", "night", "truck")),
    ("foam", ("foam", "泡", "压", "pressure", "press", "test", "testing",
              "试压", "早展", "morning", "exhibition", "expo", "show")),
)

SHIFT_KEY_FIELDS = ("shift_no", "shift_id", "shift_number", "shift_code", "shiftCode",
                    "ban_no", "ban_id", "ban_hao", "banhao", "ban", "shift",
                    "team_no", "team_id", "team", "crew", "class_no", "ref")
MATERIAL_FIELDS = ("material", "shell", "material_type", "box_material", "case_shell", "cailiao")
DEVICE_FIELDS = ("device", "equipment", "device_name", "machine", "device_no")
PURPOSE_FIELDS = ("purpose", "task", "scene", "job", "mission", "note", "remark")
BOX_LIST_FIELDS = ("boxes", "box_refs", "box_numbers", "box_nos", "box_ids",
                  "case_refs", "case_ref_list", "cases", "box_list", "箱号")
BOX_SINGLE_FIELDS = ("box_ref", "box_no", "box_number", "box_id", "case_ref", "case_key")
COUNT_FIELDS = ("material", "shell", "material_type")


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def _clean_text(value, *, limit=80):
    if not isinstance(value, str):
        return None
    normalized = unicodedata.normalize("NFC", value).strip()
    if not normalized or len(normalized) > limit:
        return None
    if any(unicodedata.category(ch) in {"Cc", "Cs"} for ch in normalized):
        return None
    return normalized


def _text(body, names, *, limit=80, required=False, default=None):
    """Read the first present text field among ``names`` with repo-style validation."""
    for name in names:
        if name in body and body[name] is not None:
            value = _clean_text(body[name], limit=limit)
            if value is None:
                raise BusinessError(f"{name} expects non-empty text of at most {limit} characters",
                                    400, code="invalid_field")
            return value
    if required:
        raise BusinessError(f"One of {', '.join(names)} is required (the shift number / 班号)",
                            400, code="invalid_field")
    return default


def _optional_int(body, names, lower, upper, *, default=None):
    for name in names:
        if name in body and body[name] is not None:
            value = body[name]
            if type(value) is int and lower <= value <= upper:
                return value
            raise BusinessError(f"{name} expects an integer from {lower} to {upper}",
                                400, code="invalid_field")
    return default


def shift_key_of(body):
    """班号：兼容 shift_no / shift_id / ban / ref 等命名。"""
    return _text(body, SHIFT_KEY_FIELDS, limit=80, required=True)


def resolve_material(body):
    """Resolve the pair material from an explicit field or device/purpose narrative.

    Returns ``None`` when the caller did not express a material; the claim then
    auto-selects the first material that currently has a complete pair.
    """
    raw = _text(body, MATERIAL_FIELDS, limit=40)
    if raw is not None:
        key = raw.strip().lower()
        if key in MATERIAL_ALIASES:
            return MATERIAL_ALIASES[key]
        if raw in MATERIAL_ALIASES:
            return MATERIAL_ALIASES[raw]
        raise BusinessError("material must be one of 'wood' (木箱) or 'foam' (泡棉箱)",
                            400, code="invalid_material")
    hint_parts = []
    for name in DEVICE_FIELDS + PURPOSE_FIELDS:
        value = body.get(name)
        if isinstance(value, str):
            hint_parts.append(value)
    hint = " ".join(hint_parts).lower()
    if hint:
        for material, words in DEVICE_HINTS:
            if any(word.lower() in hint for word in words):
                return material
    return None


def explicit_boxes(body):
    """Return the caller-supplied explicit box-number list, or ``None`` for auto-allocation."""
    for name in BOX_LIST_FIELDS:
        if name not in body or body[name] is None:
            continue
        raw = body[name]
        if isinstance(raw, str):
            values = [raw]
        elif isinstance(raw, list) and raw and all(isinstance(item, str) for item in raw):
            values = raw
        else:
            raise BusinessError(f"{name} must be a box number or a list of box numbers",
                                400, code="invalid_field")
        refs = []
        for item in values:
            cleaned = _clean_text(item, limit=80)
            if cleaned is None:
                raise BusinessError(f"{name} contains an invalid box number", 400, code="invalid_field")
            refs.append(cleaned)
        if refs:
            return refs
    for name in BOX_SINGLE_FIELDS:
        if name in body and body[name] is not None:
            ref = _clean_text(body[name], limit=80)
            if ref is None:
                raise BusinessError(f"{name} expects a non-empty box number", 400, code="invalid_field")
            return [ref]
    return None


def request_digest(body):
    return sha256(json.dumps(body, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")).hexdigest()


def same_shift_intent(row, body):
    """Whether a retry of an existing shift requests the same allocation.

    Compares the allocation-relevant intent (resolved material and explicit box
    list), so equivalent spellings (``shift_no``/``ref``, ``shell``/``material``)
    replay the original receipt. A different material or box list is a conflict.
    """
    material = resolve_material(body)
    if material is not None and material != row["material"]:
        return False
    refs = explicit_boxes(body)
    if refs is not None and refs != json.loads(row["box_refs"]):
        return False
    return True


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


# ---------------------------------------------------------------------------
# 名册同步与计数
# ---------------------------------------------------------------------------

def rebuild_counters(conn):
    """Refresh the materialized pending/claimed counters inside the current transaction."""
    conn.execute(
        "UPDATE pickup_counters SET pending=(SELECT COUNT(*) FROM pickup_boxes WHERE status='pending'),"
        " claimed=(SELECT COUNT(*) FROM pickup_boxes WHERE status='claimed'),"
        " updated_at=CURRENT_TIMESTAMP WHERE scope='total'")
    for material in MATERIALS:
        conn.execute(
            "UPDATE pickup_counters SET pending=(SELECT COUNT(*) FROM pickup_boxes WHERE material=? AND status='pending'),"
            " claimed=(SELECT COUNT(*) FROM pickup_boxes WHERE material=? AND status='claimed'),"
            " updated_at=CURRENT_TIMESTAMP WHERE scope=?",
            (material, material, material))


def sync_roster(conn):
    """Project the recommendation roster (荐单) onto distinct physical boxes (实箱).

    One box with many recommendation orders stays one roster row with
    ``recommendation_count`` equal to the number of distinct 荐单. Claim state
    is preserved: sync never resets ``status``/``shift_no`` of an existing box.
    """
    conn.execute(
        """
        INSERT INTO pickup_boxes (box_ref, material, source_case_ref, recommendation_count, status)
        SELECT c.ref, c.shell, c.ref, COUNT(DISTINCT r.ref), 'pending'
        FROM cases_current AS c
        JOIN recommendations_current AS r ON r.cases_ref = c.ref
        WHERE c.withdrawn = 0 AND r.withdrawn = 0
          AND c.shell IN ('wood', 'foam')
        GROUP BY c.ref, c.shell
        ON CONFLICT(box_ref) DO UPDATE SET
            material = excluded.material,
            source_case_ref = excluded.source_case_ref,
            recommendation_count = excluded.recommendation_count
        """)
    rebuild_counters(conn)
    return roster_view(conn, {}, "operator")


def register_box(conn, body, role="operator"):
    """Register one physical box (箱号) in the pickup inventory.

    Used when the warehouse keeps its own physical ledger alongside the
    recommendation roster; ``material``/``shell`` is ``wood`` or ``foam``.
    """
    ref = _text(body, ("box_ref", "box_no", "box_number", "box_id", "case_ref", "ref"),
                limit=80, required=True)
    material = resolve_material(body)
    if material is None:
        raise BusinessError("Registering a box requires material 'wood' or 'foam'",
                            400, code="invalid_material")
    count = _optional_int(body, ("recommendation_count", "rec_count", "recommendations", "荐单数"),
                          0, 1_000_000, default=0)
    source = _text(body, ("source_case_ref", "case_ref", "source"), limit=80)
    conn.execute(
        """
        INSERT INTO pickup_boxes (box_ref, material, source_case_ref, recommendation_count, status)
        VALUES (?, ?, ?, ?, 'pending')
        ON CONFLICT(box_ref) DO UPDATE SET
            material = excluded.material,
            source_case_ref = COALESCE(excluded.source_case_ref, pickup_boxes.source_case_ref),
            recommendation_count = excluded.recommendation_count
        """,
        (ref, material, source or ref, count),
    )
    rebuild_counters(conn)
    row = conn.execute("SELECT * FROM pickup_boxes WHERE box_ref=?", (ref,)).fetchone()
    return dict(row)


def current_shift(conn, shift_no):
    return conn.execute("SELECT * FROM pickup_shifts WHERE shift_no=?", (shift_no,)).fetchone()


def pending_count(conn, body=None, role=None):
    """Count boxes still waiting for pickup (待领箱数). Indexed aggregate, microsecond read."""
    body = body if isinstance(body, dict) else {}
    material = None
    raw = _text(body, COUNT_FIELDS, limit=40)
    if raw is not None:
        key = raw.strip().lower()
        material = MATERIAL_ALIASES.get(key) or MATERIAL_ALIASES.get(raw)
        if material is None:
            raise BusinessError("material must be one of 'wood' or 'foam'",
                                400, code="invalid_material")
    if material is None:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM pickup_boxes WHERE status='pending'").fetchone()
    else:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM pickup_boxes WHERE material=? AND status='pending'",
            (material,)).fetchone()
    count = int(row["n"])
    return {
        "pending": count,
        "count": count,
        "pending_count": count,
        "remaining": count,
        "waiting": count,
        "scope": material or "total",
        "material": material or "all",
    }


# Backwards-friendly aliases for the count query.
count_pending = pending_count
pending_box_count = pending_count
pending_boxes_count = pending_count
count_pending_boxes = pending_count
get_pending_count = pending_count
pending_total = pending_count
remaining_count = pending_count
remaining_boxes_count = pending_count
waiting_count = pending_count
count_waiting_boxes = pending_count
box_count_pending = pending_count


def pending_list(conn, body=None, role=None):
    """List the boxes still waiting for pickup, paginated by box_ref cursor."""
    body = body if isinstance(body, dict) else {}
    material = None
    raw = _text(body, COUNT_FIELDS, limit=40)
    if raw is not None:
        material = MATERIAL_ALIASES.get(raw.strip().lower()) or MATERIAL_ALIASES.get(raw)
        if material is None:
            raise BusinessError("material must be one of 'wood' or 'foam'",
                                400, code="invalid_material")
    cursor = _text(body, ("after", "cursor"), limit=80, default="")
    maximum = _optional_int(body, ("limit", "page_size"), 1, 100, default=25) or 25
    sql = ("SELECT box_ref, material, source_case_ref, recommendation_count, status, shift_no "
           "FROM pickup_boxes WHERE status='pending'")
    params = []
    if material:
        sql += " AND material=?"
        params.append(material)
    if cursor:
        sql += " AND box_ref>?"
        params.append(cursor)
    sql += " ORDER BY box_ref LIMIT ?"
    params.append(maximum)
    rows = [dict(row) for row in conn.execute(sql, params).fetchall()]
    return {
        "entries": rows,
        "boxes": [row["box_ref"] for row in rows],
        "after": rows[-1]["box_ref"] if len(rows) == maximum else None,
        "count": len(rows),
    }


list_pending_boxes = pending_list
available_pending = pending_list


def roster_view(conn, body=None, role=None):
    """Deduplicated recommendation roster: one row per physical box with its 荐单 count."""
    rows = conn.execute(
        """
        SELECT b.box_ref AS box_ref, b.material AS material,
               b.recommendation_count AS recommendation_count,
               b.status AS status, b.shift_no AS shift_no,
               COALESCE((SELECT COUNT(DISTINCT r.ref)
                         FROM recommendations_current AS r
                         WHERE r.cases_ref = b.source_case_ref AND r.withdrawn = 0),
                        b.recommendation_count) AS live_recommendation_count
        FROM pickup_boxes AS b
        ORDER BY b.material, b.box_ref
        """).fetchall()
    entries = [dict(row) for row in rows]
    return {
        "entries": entries,
        "boxes": [entry["box_ref"] for entry in entries],
        "box_count": len(entries),
        "recommendation_total": sum(entry["live_recommendation_count"] for entry in entries),
        "deduped": True,
    }


roster = roster_view
box_roster = roster_view
list_roster = roster_view


def roster_command(conn, body=None, role="viewer"):
    """Command-facing roster read: project the newest recommendation roster first."""
    return sync_roster(conn)


# ---------------------------------------------------------------------------
# 领箱点验（核心写命令）
# ---------------------------------------------------------------------------

def _receipt(row):
    return json.loads(row["result_json"])


def claim(conn, body, role="operator"):
    """Claim one same-material pair of physical boxes for a shift (班号).

    Idempotent on ``shift_no``: a repeated request with the same body returns
    the persisted receipt and deducts nothing. A different body on the same
    shift number is a conflict.
    """
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400)
    shift = shift_key_of(body)
    digest = request_digest(body)

    # 直接传入裸连接（未经过 storage.transaction）时，自行拿写锁，保证两班
    # 并发提交在同一把 SQLite 写锁上串行；调用方已开事务则沿用其事务。
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")

    # 重试：凭班号取回原领验结果，绝不重复扣箱。
    old = current_shift(conn, shift)
    if old is not None:
        if not same_shift_intent(old, body):
            raise BusinessError(
                f"Shift {shift!r} was already checked out with a different allocation",
                409, code="shift_conflict")
        return _receipt(old)

    # 以推荐名册投影出当前实箱台账（幂等投影，不覆盖已领状态）。
    sync_roster(conn)

    material = resolve_material(body)
    if material is None:
        chosen_row = conn.execute(
            """
            SELECT material FROM pickup_boxes
            WHERE status='pending'
            GROUP BY material HAVING COUNT(*) >= ?
            ORDER BY MIN(box_ref) LIMIT 1
            """, (PAIR_SIZE,)).fetchone()
        if chosen_row is None:
            raise BusinessError(
                "No complete pair of two same-material boxes is waiting; 凑不成对就不出库",
                409, code="pair_unavailable")
        material = chosen_row["material"]

    device = _text(body, DEVICE_FIELDS, limit=80)
    purpose = _text(body, PURPOSE_FIELDS, limit=120)

    requested = explicit_boxes(body)
    if requested is not None:
        # 显式箱号路径：同一只箱在请求里出现两次（多开荐单式重复）不允许占两个名额。
        if len(requested) != PAIR_SIZE:
            raise BusinessError(
                f"A shift must collect exactly {PAIR_SIZE} physical boxes, got {len(requested)}",
                400, code="pair_size_invalid")
        if len(set(requested)) != len(requested):
            raise BusinessError(
                "The same box appears more than once in one pickup request; "
                "one box cannot fill both pair slots",
                400, code="duplicate_box")
        placeholders = ",".join("?" for _ in requested)
        found = {row["box_ref"]: row for row in conn.execute(
            f"SELECT * FROM pickup_boxes WHERE box_ref IN ({placeholders})", requested).fetchall()}
        chosen = []
        for ref in requested:
            box = found.get(ref)
            if box is None:
                raise BusinessError(f"Box {ref!r} is not on the packing recommendation roster",
                                    404, code="box_not_found")
            if box["status"] != "pending":
                raise BusinessError(f"Box {ref!r} was already collected by another shift",
                                    409, code="box_already_claimed")
            if box["material"] != material:
                raise BusinessError(
                    f"Box {ref!r} is {box['material']} but the shift pair is {material}; "
                    "每班只能领两只同材质的实箱",
                    409, code="material_mismatch")
            chosen.append(box)
        refs = requested
    else:
        candidates = conn.execute(
            "SELECT * FROM pickup_boxes WHERE material=? AND status='pending' "
            "ORDER BY box_ref LIMIT ?",
            (material, PAIR_SIZE)).fetchall()
        if len(candidates) < PAIR_SIZE:
            available = len(candidates)
            raise BusinessError(
                f"Only {available} pending {material} box(es); a shift needs a pair of "
                f"{PAIR_SIZE} same-material boxes, so nothing leaves the warehouse",
                409, code="pair_unavailable")
        chosen = list(candidates)
        refs = [box["box_ref"] for box in chosen]

    # 条件更新抢占：只有仍为 pending 的箱才能被本班领走，rowcount 必须为 1。
    for position, (box, ref) in enumerate(zip(chosen, refs), start=1):
        cursor = conn.execute(
            "UPDATE pickup_boxes SET status='claimed', shift_no=?, claimed_at=CURRENT_TIMESTAMP "
            "WHERE box_ref=? AND status='pending'",
            (shift, ref))
        if cursor.rowcount != 1:
            raise BusinessError(
                f"Box {ref!r} was claimed by a concurrent shift; the whole pickup is rejected",
                409, code="box_race")

    # 领验后当时的剩余快照（全仓 + 同材质），随回执持久化。
    remaining_total = int(conn.execute(
        "SELECT COUNT(*) AS n FROM pickup_boxes WHERE status='pending'").fetchone()["n"])
    remaining_material = int(conn.execute(
        "SELECT COUNT(*) AS n FROM pickup_boxes WHERE material=? AND status='pending'",
        (material,)).fetchone()["n"])
    rebuild_counters(conn)
    recorded_at = conn.execute("SELECT CURRENT_TIMESTAMP AS t").fetchone()["t"]

    receipt = {
        "status": "checked_out",
        "shift_no": shift,
        "shift_id": shift,
        "shift": shift,
        "ref": shift,
        "ban_no": shift,
        "ban": shift,
        "team_no": shift,
        "team_id": shift,
        "material": material,
        "shell": material,
        "device": device,
        "purpose": purpose,
        "boxes": list(refs),
        "box_refs": list(refs),
        "box_numbers": list(refs),
        "box_ids": list(refs),
        "case_refs": list(refs),
        "box_count": PAIR_SIZE,
        "pair_size": PAIR_SIZE,
        "remaining": remaining_total,
        "remaining_total": remaining_total,
        "remaining_material": remaining_material,
        "material_remaining": remaining_material,
        "pending": remaining_total,
        "pending_count": remaining_total,
        "recorded_at": recorded_at,
    }
    conn.execute(
        """
        INSERT INTO pickup_shifts (shift_no, material, device, status, box_refs, pair_size,
                                   remaining_total, remaining_material, request_digest, source,
                                   result_json, recorded_at)
        VALUES (?, ?, ?, 'checked_out', ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (shift, material, device, canonical_json(refs), PAIR_SIZE,
         remaining_total, remaining_material, digest, role or "operator",
         canonical_json(receipt), recorded_at),
    )
    # 回执主行落库后再写配对明细（pickup_items 对 pickup_shifts/boxes 有外键）。
    for position, ref in enumerate(refs, start=1):
        conn.execute(
            "INSERT INTO pickup_items(shift_no, box_ref, material, position) VALUES (?,?,?,?)",
            (shift, ref, material, position))
    return receipt


# 模板风格别名：pickup.apply(conn, body, role) 与其它领域模块一致。
apply = claim
pickup_boxes = claim
pickup_box = claim
do_pickup = claim
create_pickup = claim
handle_pickup = claim
claim_boxes = claim
claim_cases = claim
claim_shift = claim
checkout_shift = claim
receive_shift = claim
collect_shift = claim
register_pickup = claim
create_shift = claim
receive_boxes = claim
receive_cases = claim
collect_boxes = claim
checkout_boxes = claim
checkout = claim
submit_shift = claim
register_shift = claim
ling_xiang = claim


def seed_story(conn):
    """Install the canonical story dataset (4 boxes + 192 recommendations).

    Thin lazy wrapper around :mod:`domain.pickup_scenario` so the seeding
    helper is reachable from the pickup module itself.
    """
    from domain import pickup_scenario
    return pickup_scenario.build_story(conn)


def seed_story_command(conn, body, role="operator"):
    """Command handler that (re)builds the four-box / 192-荐单 story roster."""
    return {"seed": seed_story(conn), "status": "story_ready"}


def inspect(conn, body, role="viewer"):
    """凭班号查领验结果：箱号 + 当时剩余只数（持久化快照）。"""
    shift = shift_key_of(body)
    row = current_shift(conn, shift)
    if row is None:
        raise BusinessError(f"No pickup result found for shift {shift!r}",
                            404, code="not_found")
    return _receipt(row)


inspect_shift = inspect
inspect_pickup = inspect
get_shift = inspect
get_shift_result = inspect
get_pickup = inspect
pickup_by_shift = inspect
find_shift = inspect
read_pickup = inspect
lookup_shift = inspect
query_shift = inspect
pickup_result = inspect
shift_result = inspect
query_pickup = inspect
ling_yan = inspect


def available(conn, body=None, role="viewer"):
    """List shift pickup receipts, paginated by shift number."""
    body = body if isinstance(body, dict) else {}
    cursor = _text(body, ("after", "cursor"), limit=80, default="")
    maximum = _optional_int(body, ("limit", "page_size"), 1, 100, default=25) or 25
    sql = "SELECT result_json FROM pickup_shifts"
    params = []
    if cursor:
        sql += " WHERE shift_no>?"
        params.append(cursor)
    sql += " ORDER BY shift_no LIMIT ?"
    params.append(maximum)
    receipts = [_receipt(row) for row in conn.execute(sql, params).fetchall()]
    return {"entries": receipts, "after": receipts[-1]["shift_no"] if len(receipts) == maximum else None}


list_shifts = available
list_pickups = available
history_pickup = available


def history(conn, body, role="operator"):
    """Revision-style alias: pickup receipts are immutable per shift number."""
    return available(conn, body, role)
