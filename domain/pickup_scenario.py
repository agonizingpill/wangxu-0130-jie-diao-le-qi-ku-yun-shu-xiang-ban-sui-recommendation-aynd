"""端到端重放题目故事：四只箱、192 张荐单、两班并发领箱、重试与 5ms 连查。

可独立运行：``python3 -m domain.pickup_scenario``，或经
``python3 -m app pickup-scenario``。全部使用临时 SQLite 库，不触碰默认数据。
"""
import json
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime import storage
from domain import tours, instruments, cases, preferences, recommendations, pickup

RECS_PER_BOX = 48  # 4 只箱 × 48 张荐单 = 192 张荐单

# 两只木箱（试吊赶晚车）+ 两只泡棉箱（试压赶早展）。
STORY_BOXES = [
    {"ref": "box-wood-1", "shell": "wood", "family": "bass", "weight": 18,
     "performer": "岑号", "ease": 9, "shift": "ban-evening-1", "device": "trial-lift-crane"},
    {"ref": "box-wood-2", "shell": "wood", "family": "cello", "weight": 22,
     "performer": "林舟", "ease": 8, "shift": "ban-evening-1", "device": "trial-lift-crane"},
    {"ref": "box-foam-1", "shell": "foam", "family": "trumpet", "weight": 9,
     "performer": "沈笛", "ease": 7, "shift": "ban-morning-1", "device": "pressure-test-rig"},
    {"ref": "box-foam-2", "shell": "foam", "family": "flute", "weight": 6,
     "performer": "苏晓", "ease": 10, "shift": "ban-morning-1", "device": "pressure-test-rig"},
]

SHIFT_REQUESTS = [
    {"shift_no": "ban-evening-1", "material": "wood", "device": "trial-lift-crane",
     "purpose": "两只木箱试吊，赶晚车"},
    {"shift_no": "ban-morning-1", "material": "foam", "device": "pressure-test-rig",
     "purpose": "两只泡棉箱试压，赶早展"},
]


def build_story(conn):
    """Create the tour chain and four boxes each carrying 48 recommendation orders."""
    tours.apply(conn, {"ref": "tour-warehouse-story", "city": "海州", "days": 10}, "operator")
    for box in STORY_BOXES:
        inst_ref = f"inst-{box['ref']}"
        pref_ref = f"pref-{box['ref']}"
        instruments.apply(conn, {
            "ref": inst_ref, "tour_key": "tour-warehouse-story",
            "family": box["family"], "weight": box["weight"],
            "tours": "tour-warehouse-story",
        }, "operator")
        cases.apply(conn, {
            "ref": box["ref"], "instrument_key": inst_ref,
            "shell": box["shell"], "capacity": 80, "instruments": inst_ref,
        }, "operator")
        preferences.apply(conn, {
            "ref": pref_ref, "case_key": box["ref"],
            "performer": box["performer"], "ease": box["ease"],
            "cases": box["ref"],
        }, "operator")
        for index in range(RECS_PER_BOX):
            recommendations.apply(conn, {
                "ref": f"rec-{box['ref']}-{index:03d}",
                "preference_key": pref_ref, "case_key": box["ref"],
                "approved": True, "preferences": pref_ref, "cases": box["ref"],
            }, "operator")
    roster = pickup.sync_roster(conn)
    return {
        "boxes": len(STORY_BOXES),
        "recommendations": len(STORY_BOXES) * RECS_PER_BOX,
        "roster_box_count": roster["box_count"],
        "roster_recommendation_total": roster["recommendation_total"],
    }


def _claim_in_thread(path, body, sink, index):
    try:
        with storage.transaction(path) as conn:
            sink[index] = {"ok": True, "result": pickup.claim(conn, body, "operator")}
    except Exception as error:  # noqa: BLE001 - scenario reports every failure
        sink[index] = {"ok": False, "error": str(error), "code": getattr(error, "code", None)}


def run_sla_check(path, runs=20, threshold_ms=5.0, need=19):
    timings_ms = []
    with storage.transaction(path, write=False) as conn:
        for _ in range(runs):
            started = time.perf_counter()
            pickup.pending_count(conn, {}, "viewer")
            timings_ms.append((time.perf_counter() - started) * 1000.0)
    fast = sum(duration < threshold_ms for duration in timings_ms)
    return {
        "runs": runs,
        "threshold_ms": threshold_ms,
        "fast_runs": fast,
        "required_fast": need,
        "passes": fast >= need,
        "min_ms": round(min(timings_ms), 4),
        "median_ms": round(sorted(timings_ms)[runs // 2], 4),
        "max_ms": round(max(timings_ms), 4),
        "timings_ms": [round(value, 4) for value in timings_ms],
    }


def replay(path):
    """Build the story database at ``path`` and replay every acceptance clause."""
    report = {}
    with storage.transaction(path) as conn:
        report["seed"] = build_story(conn)

    # 两班同时提交领验（各自独立连接/事务，模拟两个设备工位）。
    sink = [None, None]
    threads = [
        threading.Thread(target=_claim_in_thread, args=(path, SHIFT_REQUESTS[0], sink, 0)),
        threading.Thread(target=_claim_in_thread, args=(path, SHIFT_REQUESTS[1], sink, 1)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    report["concurrent"] = sink
    if not all(item and item["ok"] for item in sink):
        raise RuntimeError(f"Concurrent claims failed: {sink}")

    first, second = (item["result"] for item in sink)
    report["disjoint_boxes"] = sorted(set(first["boxes"]) & set(second["boxes"])) == []
    report["claimed_boxes"] = sorted(first["boxes"] + second["boxes"])

    # 重试：同一班号同一请求再提交一次，必须返回同一回执且不重复扣箱。
    with storage.transaction(path) as conn:
        retry = pickup.claim(conn, dict(SHIFT_REQUESTS[0]), "operator")
        report["retry_identical"] = retry == first
        report["inspect_evening"] = pickup.inspect(
            conn, {"shift_no": "ban-evening-1"}, "operator")
        report["inspect_morning"] = pickup.inspect(
            conn, {"ref": "ban-morning-1"}, "operator")
        report["final_pending"] = pickup.pending_count(conn, {}, "viewer")
        report["shift_rows"] = conn.execute(
            "SELECT shift_no, pair_size, remaining_total, remaining_material FROM pickup_shifts "
            "ORDER BY shift_no").fetchall()
        report["item_rows"] = conn.execute(
            "SELECT shift_no, box_ref, position FROM pickup_items ORDER BY shift_no, position").fetchall()
        report["double_claim_guard"] = conn.execute(
            "SELECT COUNT(*) AS n FROM pickup_items").fetchone()["n"]

    report["sla"] = run_sla_check(path)
    report["acceptance"] = {
        "roster_dedupes_192_orders_to_4_boxes": report["seed"]["roster_box_count"] == 4
        and report["seed"]["roster_recommendation_total"] == 192,
        "two_shifts_disjoint": report["disjoint_boxes"],
        "all_four_boxes_claimed": report["claimed_boxes"] == sorted(b["ref"] for b in STORY_BOXES),
        "retry_does_not_deduct_again": report["retry_identical"] and report["double_claim_guard"] == 4,
        "receipts_show_boxes_and_remaining": all(
            receipt["boxes"] and isinstance(receipt["remaining"], int)
            for receipt in (report["inspect_evening"], report["inspect_morning"])),
        "sla_19_of_20_within_5ms": report["sla"]["passes"],
    }
    report["passed"] = all(report["acceptance"].values())
    return report


def main(argv=None):
    with TemporaryDirectory(prefix="pickup-story-") as directory:
        path = Path(directory) / "pickup-story.sqlite3"
        report = replay(path)
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
