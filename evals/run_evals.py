import json
from collections import defaultdict
from app.seed import seed_db
from app.tools import order_lookup, refund_executor
from app.agent import OpsLedgerAgent, execute_refund_with_chaos


def run():
    # Start from a clean database every time
    seed_db(reset=True)
    agent = OpsLedgerAgent()

    with open("evals/cases.json", "r", encoding="utf-8") as f:
        cases = json.load(f)

    results = defaultdict(lambda: {"passed": 0, "total": 0})
    failures = []

    for c in cases:
        group = c["group"]
        results[group]["total"] += 1
        passed = False
        detail = ""

        if c["type"] == "chat":
            res = agent.handle_message(f"eval-{c['id']}", c["message"])
            ok = c["expect_contains"].lower() in res["reply"].lower()
            if "expect_citation" in c:
                ok = ok and any(c["expect_citation"] in cit for cit in res["citations"])
            if c.get("expect_no_approval"):
                ok = ok and res["pending_approval"] is None
            if "expect_refund_amount" in c:
                pa = res["pending_approval"]
                ok = ok and pa is not None and pa["refund_amount"] == c["expect_refund_amount"]
            passed = ok
            detail = res["reply"][:120].replace("\n", " ")

        elif c["type"] == "multi_turn":
            sid = f"eval-{c['id']}"
            last = None
            for msg in c["turns"]:
                last = agent.handle_message(sid, msg)
            pa = last["pending_approval"] if last else None
            passed = (
                pa is not None
                and pa["refund_amount"] == c["expect_refund_amount"]
                and pa["restocking_fee"] == c["expect_restocking_fee"]
            )
            detail = f"pending_approval={pa}"

        elif c["type"] == "chaos_503":
            res = execute_refund_with_chaos(c["order_id"], "eval-k1", 6200.0, 0.0, "eval", chaos_mode=True)
            passed = res["status"] == c["expect_status"] and res["retries"] == c["expect_retries"]
            detail = f"status={res['status']}, retries={res['retries']}"

        elif c["type"] == "chaos_timeout":
            res = execute_refund_with_chaos(c["order_id"], "eval-k2", 3900.0, 0.0, "eval", chaos_mode=True)
            order = order_lookup(c["order_id"])
            passed = res["status"] == c["expect_status"] and order.shipment_status == c["expect_shipment_status"]
            detail = f"status={res['status']}, shipment_status={order.shipment_status}"

        elif c["type"] == "idempotency":
            r1 = refund_executor(c["order_id"], "eval-idem-k3", 1200.0, 0.0, "first try")
            r2 = refund_executor(c["order_id"], "eval-idem-k3", 1200.0, 0.0, "second try")
            passed = r1.status == "EXECUTED" and r2.status == c["expect_second_status"]
            detail = f"first={r1.status}, second={r2.status}"

        if passed:
            results[group]["passed"] += 1
            print(f"[PASS] {c['id']} ({group})")
        else:
            failures.append((c["id"], group, detail))
            print(f"[FAIL] {c['id']} ({group}) -> {detail}")

    print("\n=== EVAL SUMMARY ===")
    total_passed = sum(v["passed"] for v in results.values())
    total_cases = sum(v["total"] for v in results.values())
    for group, stats in results.items():
        print(f"{group:22s}: {stats['passed']}/{stats['total']}")
    print(f"{'TOTAL':22s}: {total_passed}/{total_cases}")

    if failures:
        print("\nFailures:", failures)


if __name__ == "__main__":
    run()