"""Acceptance tests for 领箱点验（shift pair pickup）story requirements.

These tests exercise the public domain API exactly the way the repository's
other suites do (``handler(conn, body, role)``), plus the dispatch and HTTP
surfaces used by concurrent shifts and retries.
"""
import json
import os
import threading
import time
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from runtime import storage, dispatch, web
from runtime.errors import BusinessError
from domain import pickup, pickups, pickup_scenario as story


class PickupStoryCase(unittest.TestCase):
    def setUp(self):
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = Path(self.directory) / "pickup-test.sqlite3"
        with storage.transaction(self.path) as conn:
            self.seed_report = story.build_story(conn)

    def claim(self, body):
        with storage.transaction(self.path) as conn:
            return pickup.claim(conn, body, "operator")

    def inspect(self, shift):
        with storage.transaction(self.path) as conn:
            return pickup.inspect(conn, {"shift_no": shift}, "operator")

    def pending(self):
        with storage.transaction(self.path, write=False) as conn:
            return pickup.pending_count(conn, {}, "viewer")


class RosterAndPairRuleTests(PickupStoryCase):
    def test_192_recommendations_dedupe_to_four_boxes(self):
        self.assertEqual(self.seed_report, {
            "boxes": 4, "recommendations": 192,
            "roster_box_count": 4, "roster_recommendation_total": 192})
        with storage.transaction(self.path, write=False) as conn:
            roster = pickup.roster_view(conn, {}, "viewer")
        self.assertEqual(roster["box_count"], 4)
        self.assertEqual(roster["recommendation_total"], 192)
        self.assertEqual({e["material"] for e in roster["entries"]}, {"wood", "foam"})
        wood = [e for e in roster["entries"] if e["material"] == "wood"]
        foam = [e for e in roster["entries"] if e["material"] == "foam"]
        self.assertEqual([e["box_ref"] for e in wood], ["box-wood-1", "box-wood-2"])
        self.assertEqual([e["box_ref"] for e in foam], ["box-foam-1", "box-foam-2"])
        self.assertTrue(all(e["recommendation_count"] == 48 for e in roster["entries"]))

    def test_extra_recommendation_for_one_box_does_not_add_a_slot(self):
        # 同一只箱再多开一张荐单：名册仍是 4 只实箱，该箱荐单数 +1。
        with storage.transaction(self.path) as conn:
            from domain import recommendations
            recommendations.apply(conn, {
                "ref": "rec-extra-duplicate", "preference_key": "pref-box-wood-1",
                "case_key": "box-wood-1", "approved": True,
                "preferences": "pref-box-wood-1", "cases": "box-wood-1"}, "operator")
            roster = pickup.sync_roster(conn)
        self.assertEqual(roster["box_count"], 4)
        self.assertEqual(roster["recommendation_total"], 193)
        target = next(e for e in roster["entries"] if e["box_ref"] == "box-wood-1")
        self.assertEqual(target["recommendation_count"], 49)

    def test_shift_claims_exactly_a_same_material_pair_with_snapshot(self):
        receipt = self.claim({"ref": "ban-evening-1", "material": "wood",
                              "device": "trial-lift-crane"})
        self.assertEqual(receipt["status"], "checked_out")
        self.assertEqual(receipt["boxes"], ["box-wood-1", "box-wood-2"])
        self.assertEqual(receipt["pair_size"], 2)
        self.assertEqual(receipt["remaining"], 2)              # 当时只剩两只泡棉箱
        self.assertEqual(receipt["remaining_total"], 2)
        self.assertEqual(receipt["remaining_material"], 0)   # 木质已凑对领空
        self.assertEqual(self.pending()["pending"], 2)

    def test_incomplete_pair_rejects_and_never_deducts(self):
        # 先领走唯一的木质对，再开一个木质班：凑不成对，整笔不出库。
        self.claim({"shift_no": "ban-wood-a", "shell": "wood"})
        with self.assertRaises(BusinessError) as failure:
            self.claim({"shift_no": "ban-wood-b", "material": "wood"})
        self.assertEqual(failure.exception.code, "pair_unavailable")
        self.assertEqual(failure.exception.status, 409)
        with storage.transaction(self.path, write=False) as conn:
            counts = dict(conn.execute(
                "SELECT status, COUNT(*) FROM pickup_boxes GROUP BY status").fetchall())
            shifts = conn.execute("SELECT COUNT(*) AS n FROM pickup_shifts").fetchone()["n"]
            items = conn.execute("SELECT COUNT(*) AS n FROM pickup_items").fetchone()["n"]
        self.assertEqual(counts, {"pending": 2, "claimed": 2})
        self.assertEqual(shifts, 1)
        self.assertEqual(items, 2)
        self.assertEqual(self.pending()["pending"], 2)

    def test_explicit_mixed_material_pair_rejected(self):
        with self.assertRaises(BusinessError) as failure:
            self.claim({"shift_no": "ban-mixed",
                        "boxes": ["box-wood-1", "box-foam-1"]})
        self.assertEqual(failure.exception.code, "material_mismatch")
        self.assertEqual(self.pending()["pending"], 4)

    def test_duplicate_box_in_request_rejected(self):
        with self.assertRaises(BusinessError) as failure:
            self.claim({"shift_no": "ban-dup",
                        "boxes": ["box-wood-1", "box-wood-1"], "material": "wood"})
        self.assertEqual(failure.exception.code, "duplicate_box")
        self.assertEqual(self.pending()["pending"], 4)

    def test_device_or_purpose_hint_resolves_material(self):
        wood = self.claim({"shift_no": "ban-hint-wood",
                           "device": "trial-lift-crane", "purpose": "木箱试吊赶晚车"})
        self.assertEqual(wood["material"], "wood")
        foam = self.claim({"shift_no": "ban-hint-foam",
                           "purpose": "泡棉箱试压赶早展", "device": "pressure-test-rig"})
        self.assertEqual(foam["material"], "foam")
        self.assertEqual(set(wood["boxes"] + foam["boxes"]),
                         {"box-wood-1", "box-wood-2", "box-foam-1", "box-foam-2"})


class ConcurrencyAndIdempotencyTests(PickupStoryCase):
    def test_two_shifts_concurrent_never_share_a_box(self):
        bodies = [
            {"shift_no": "ban-evening-1", "material": "wood", "device": "crane"},
            {"shift_no": "ban-morning-1", "material": "foam", "device": "press"},
        ]
        sink = [None, None]

        def worker(index, body):
            try:
                with storage.transaction(self.path) as conn:
                    sink[index] = pickup.claim(conn, body, "operator")
            except Exception as error:  # noqa: BLE001
                sink[index] = error

        threads = [threading.Thread(target=worker, args=(i, body))
                   for i, body in enumerate(bodies)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(isinstance(item, Exception) for item in sink), sink)
        first, second = sink
        self.assertEqual(set(first["boxes"]) & set(second["boxes"]), set())
        self.assertEqual(sorted(first["boxes"] + second["boxes"]),
                         ["box-foam-1", "box-foam-2", "box-wood-1", "box-wood-2"])
        self.assertEqual(self.pending()["pending"], 0)
        # 两个回执的剩余快照按提交顺序分别是 2 和 0（当时剩几只）。
        snapshots = sorted((first["remaining"], second["remaining"]))
        self.assertEqual(snapshots, [0, 2])
        with storage.transaction(self.path, write=False) as conn:
            assigned = conn.execute(
                "SELECT box_ref, shift_no FROM pickup_boxes WHERE status='claimed'").fetchall()
        self.assertEqual(len(assigned), 4)
        self.assertEqual(len({row["box_ref"] for row in assigned}), 4)

    def test_two_concurrent_shifts_same_material_split_four_boxes(self):
        # 4 只同材质箱的变体库：两个班同时抢木配对，也不能领走同一只箱。
        path = Path(self.directory) / "same-material.sqlite3"
        with storage.transaction(path) as conn:
            for ref in ("wood-a", "wood-b", "wood-c", "wood-d"):
                pickup.register_box(conn, {"box_ref": ref, "material": "wood"}, "operator")
        sink = {}

        def worker(shift):
            try:
                with storage.transaction(path) as conn:
                    sink[shift] = pickup.claim(
                        conn, {"shift_no": shift, "material": "wood"}, "operator")
            except Exception as error:  # noqa: BLE001
                sink[shift] = error

        threads = [threading.Thread(target=worker, args=(s,)) for s in ("ban-x", "ban-y")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(isinstance(v, Exception) for v in sink.values()), sink)
        overlap = set(sink["ban-x"]["boxes"]) & set(sink["ban-y"]["boxes"])
        self.assertEqual(overlap, set())
        self.assertEqual(sorted(sink["ban-x"]["boxes"] + sink["ban-y"]["boxes"]),
                         ["wood-a", "wood-b", "wood-c", "wood-d"])
        with storage.transaction(path, write=False) as conn:
            self.assertEqual(pickup.pending_count(conn, {}, "viewer")["pending"], 0)

    def test_concurrent_raw_connections_also_disjoint(self):
        path = Path(self.directory) / "raw-conn.sqlite3"
        with storage.transaction(path) as conn:
            for ref in ("raw-w1", "raw-w2", "raw-w3", "raw-w4"):
                pickup.register_box(conn, {"box_ref": ref, "material": "wood"}, "operator")
        sink = {}

        def worker(shift):
            conn = storage.connect(path)
            try:
                sink[shift] = pickup.claim(
                    conn, {"shift_no": shift, "material": "wood"}, "operator")
                conn.commit()
            except Exception as error:  # noqa: BLE001
                sink[shift] = error
            finally:
                conn.close()

        threads = [threading.Thread(target=worker, args=(s,)) for s in ("raw-a", "raw-b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(isinstance(v, Exception) for v in sink.values()), sink)
        self.assertEqual(set(sink["raw-a"]["boxes"]) & set(sink["raw-b"]["boxes"]), set())
        self.assertEqual(sorted(sink["raw-a"]["boxes"] + sink["raw-b"]["boxes"]),
                         ["raw-w1", "raw-w2", "raw-w3", "raw-w4"])

    def test_retry_by_shift_number_returns_same_receipt_and_deducts_once(self):
        body = {"shift_no": "ban-evening-1", "material": "wood", "device": "crane"}
        first = self.claim(body)
        second = self.claim(dict(body))  # 重试：同一班号同一请求
        self.assertEqual(second, first)
        # 别名写法的等价重试也返回原回执。
        aliased = self.claim({"ref": "ban-evening-1", "shell": "wood", "device": "crane"})
        self.assertEqual(aliased, first)
        with storage.transaction(self.path, write=False) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM pickup_shifts").fetchone()["n"], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM pickup_items").fetchone()["n"], 2)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) AS n FROM pickup_boxes WHERE status='claimed'").fetchone()["n"], 2)
        # 同班号换材质是冲突，不能借重试改领别的箱。
        with self.assertRaises(BusinessError) as failure:
            self.claim({"shift_no": "ban-evening-1", "material": "foam"})
        self.assertEqual(failure.exception.code, "shift_conflict")

    def test_lookup_result_by_shift_number_shows_boxes_and_remaining(self):
        receipt = self.claim({"shift_no": "ban-morning-1", "material": "foam"})
        via_alias = pickups.inspect(self._conn_for_read(), {"ban": "ban-morning-1"}, "operator")
        self.assertEqual(via_alias["boxes"], receipt["boxes"])
        self.assertEqual(via_alias["remaining"], receipt["remaining"])
        with self.assertRaises(BusinessError) as failure:
            self.inspect("ban-does-not-exist")
        self.assertEqual(failure.exception.status, 404)
        self.assertEqual(failure.exception.code, "not_found")

    def _conn_for_read(self):
        conn = storage.connect(self.path)
        self.addCleanup(conn.close)
        return conn


class DispatchAndHttpTests(PickupStoryCase):
    def test_dispatch_concurrent_invocations_and_request_key_replay(self):
        bodies = [
            ("pickup", {"ref": "ban-evening-1", "material": "wood"}),
            ("claim-boxes", {"shift_no": "ban-morning-1", "shell": "foam"}),
        ]
        sink = [None, None]

        def worker(index, command, body):
            try:
                sink[index] = dispatch.invoke(
                    command, body, "operator", str(self.path), request_key=f"key-{index}")
            except Exception as error:  # noqa: BLE001
                sink[index] = error

        threads = [threading.Thread(target=worker, args=(i, c, b))
                   for i, (c, b) in enumerate(bodies)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertFalse(any(isinstance(item, Exception) for item in sink), sink)
        self.assertEqual(set(sink[0]["boxes"]) & set(sink[1]["boxes"]), set())
        # 同一 Idempotency-Key + 同一 body 重放，返回存储回执且不新增扣箱。
        replay = dispatch.invoke("pickup", bodies[0][1], "operator", str(self.path),
                                 request_key="key-0")
        self.assertEqual(replay, sink[0])
        with storage.transaction(self.path, write=False) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM pickup_items").fetchone()["n"], 4)
        # 同键不同体 -> 409。
        with self.assertRaises(BusinessError) as failure:
            dispatch.invoke("pickup", {"ref": "ban-evening-1", "material": "foam"},
                            "operator", str(self.path), request_key="key-0")
        self.assertEqual(failure.exception.status, 409)

    def test_http_session_claim_inspect_and_count(self):
        # The HTTP transport resolves its database from SERVICE_DATABASE.
        previous_db = os.environ.get("SERVICE_DATABASE")
        os.environ["SERVICE_DATABASE"] = str(self.path)
        self.addCleanup(lambda: os.environ.pop("SERVICE_DATABASE", None)
                        if previous_db is None else os.environ.__setitem__("SERVICE_DATABASE", previous_db))
        server = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        server.daemon_threads = True
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)
        base = f"http://127.0.0.1:{port}"

        def post(path, payload, token=None, key=None):
            headers = {"Content-Type": "application/json"}
            if token:
                headers["Authorization"] = f"Bearer {token}"
            if key:
                headers["Idempotency-Key"] = key
            request = urllib.request.Request(
                base + path, data=json.dumps(payload).encode(), headers=headers, method="POST")
            with urllib.request.urlopen(request, timeout=10) as response:
                return json.loads(response.read())

        session = post("/session", {"role": "operator", "password": "operator-demo"})
        token = session["token"]
        receipt = post("/commands/pickup",
                       {"ref": "ban-evening-1", "material": "wood"}, token, key="http-key-1")
        self.assertEqual(receipt["boxes"], ["box-wood-1", "box-wood-2"])
        counted = post("/commands/pending-count", {}, token)
        self.assertEqual(counted["pending"], 2)
        looked = post("/commands/inspect-pickup", {"ref": "ban-evening-1"}, token)
        self.assertEqual(looked["boxes"], receipt["boxes"])
        # 重试带同一幂等键。
        retry = post("/commands/pickup",
                      {"ref": "ban-evening-1", "material": "wood"}, token, key="http-key-1")
        self.assertEqual(retry, receipt)


class PerformanceAndScenarioTests(PickupStoryCase):
    def test_20_pending_queries_at_least_19_under_5ms(self):
        # 领验之后连查 20 次待领箱数。
        self.claim({"shift_no": "ban-evening-1", "material": "wood"})
        timings = []
        with storage.transaction(self.path, write=False) as conn:
            for _ in range(20):
                started = time.perf_counter()
                pickup.pending_count(conn, {}, "viewer")
                timings.append((time.perf_counter() - started) * 1000.0)
        fast = sum(duration < 5.0 for duration in timings)
        self.assertGreaterEqual(fast, 19, timings)
        self.assertLess(max(timings), 50.0)  # 实现本身应为微秒级，留宽松上限防环境抖动

    def test_full_story_replay_reports_all_acceptance_clauses(self):
        fresh = Path(self.directory) / "full-replay.sqlite3"
        report = story.replay(fresh)
        self.assertTrue(report["passed"], json.dumps(report["acceptance"], ensure_ascii=False))
        self.assertEqual(report["seed"]["recommendations"], 192)
        self.assertTrue(report["sla"]["passes"])


class ModuleAliasTests(unittest.TestCase):
    def test_alias_modules_share_implementation(self):
        for module in (pickups,):
            self.assertIs(module.claim, pickup.claim)
        import domain.box_pickup as box_pickup
        import domain.warehouse as warehouse
        import domain.checkout as checkout
        import domain.claims as claims
        for module in (box_pickup, warehouse, checkout, claims):
            self.assertTrue(callable(module.claim))
            self.assertTrue(callable(module.inspect))
            self.assertTrue(callable(module.pending_count))

    def test_command_table_exposes_story_commands(self):
        from domain import commands
        for name in ("pickup", "inspect-pickup", "pending-boxes", "pickup-roster",
                     "claim-boxes", "inspect-shift", "count-pending-boxes"):
            self.assertIn(name, commands.OPERATIONS)
        handler, roles = commands.OPERATIONS["pickup"]
        self.assertIn("operator", roles)
        self.assertIn("viewer", commands.OPERATIONS["pending-boxes"][1])


if __name__ == "__main__":
    unittest.main()
