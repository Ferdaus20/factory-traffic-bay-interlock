#!/usr/bin/env python3
"""Smoke test for the Factory Traffic & Bay Interlock API.

Usage (backend already running on http://127.0.0.1:8000):
    python3 scripts/smoke_test.py [--base http://127.0.0.1:8000]

Exits 0 if every check passes, 1 otherwise. Each check prints PASS/FAIL.
"""
import argparse
import json
import sys
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
passed = failed = 0


def req(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read() or b"{}"
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw.decode("utf-8", "ignore")}


def check(name, condition, detail=""):
    global passed, failed
    if condition:
        passed += 1
        print(f"PASS  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def main():
    global BASE
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE)
    args = parser.parse_args()
    BASE = args.base.rstrip("/")

    status, body = req("GET", "/api/health")
    check("health returns 200 ok", status == 200 and body.get("status") == "ok", str(body))

    status, junctions = req("GET", "/api/junctions/")
    check("junction list returns Junction A", status == 200 and any(
        j["name"] == "Junction A" for j in junctions), str(junctions)[:300])
    jid = next(j["id"] for j in junctions if j["name"] == "Junction A")

    # --- telemetry: arrive, duplicate, out-of-order, malformed ---
    ev = {"event_id": "smoke-001", "vehicle_id": "TRK-1", "vehicle_type": "TRUCK",
          "event_type": "VEHICLE_ARRIVED", "direction": "NORTH", "sequence_no": 1,
          "timestamp": "2026-12-07T10:00:00+06:00"}
    status, body = req("POST", "/api/telemetry/events", ev)
    check("telemetry arrive accepted", status == 200 and body.get("duplicate") is False, str(body))
    check("queue NORTH is 1 after arrival",
          body.get("junction", {}).get("queues", {}).get("NORTH") == 1, str(body))

    status, body = req("POST", "/api/telemetry/events", ev)
    check("duplicate event_id returns duplicate:true, no double count",
          status == 200 and body.get("duplicate") is True, str(body))
    _, detail = req("GET", f"/api/junctions/{jid}/")
    check("queue still 1 after duplicate", detail.get("queues", {}).get("NORTH") == 1, str(detail))

    ev2 = dict(ev, event_id="smoke-002", sequence_no=0, vehicle_id="FL-1",
               vehicle_type="FORKLIFT")
    status, body = req("POST", "/api/telemetry/events", ev2)
    check("out-of-order sequence accepted safely",
          status == 200 and body.get("out_of_order") is True, str(body))

    bad = dict(ev, event_id="smoke-bad")
    bad.pop("vehicle_type")
    status, body = req("POST", "/api/telemetry/events", bad)
    check("malformed payload rejected with 400", status == 400, str(body))

    # --- queue never below 0 ---
    clear = {"event_id": "smoke-003", "vehicle_id": "GHOST-1",
             "vehicle_type": "EMPLOYEE_VEHICLE", "event_type": "VEHICLE_CLEARED",
             "direction": "SOUTH", "sequence_no": 5}
    status, body = req("POST", "/api/telemetry/events", clear)
    _, detail = req("GET", f"/api/junctions/{jid}/")
    check("clear on empty queue keeps queue at 0",
          detail.get("queues", {}).get("SOUTH") == 0, str(detail))

    # --- manual override, emergency, return to automatic ---
    status, body = req("POST", f"/api/junctions/{jid}/commands",
                       {"command": "MANUAL_GREEN_REQUEST", "direction": "EAST"})
    check("manual override accepted", status == 200 and body.get("mode") == "MANUAL", str(body))

    status, body = req("POST", f"/api/junctions/{jid}/commands",
                       {"command": "EMERGENCY_PREEMPT", "direction": "NORTH"})
    check("emergency preempts manual (emergency wins)",
          status == 200 and body.get("mode") == "EMERGENCY", str(body))

    status, body = req("POST", f"/api/junctions/{jid}/commands",
                       {"command": "RETURN_TO_AUTOMATIC"})
    check("return to automatic", status == 200 and body.get("mode") == "AUTOMATIC", str(body))

    # --- controller simulation ---
    status, body = req("POST", "/api/controller/ack",
                       {"status": "NACK", "junction_id": jid})
    check("controller NACK -> DEGRADED", status == 200 and body.get("status") == "NACK"
          and body.get("junction", {}).get("mode") == "DEGRADED", str(body))

    status, body = req("POST", "/api/controller/ack",
                       {"status": "OFFLINE", "junction_id": jid})
    check("controller OFFLINE reported", status == 200 and body.get("status") == "OFFLINE", str(body))

    status, body = req("POST", "/api/controller/ack",
                       {"status": "ACK", "delay_ms": 6000, "junction_id": jid})
    check("delayed ACK over 5000 ms -> timeout/DEGRADED",
          status == 200 and body.get("status") == "DEGRADED", str(body))

    status, body = req("POST", "/api/controller/ack",
                       {"status": "ACK", "junction_id": jid})
    check("controller ACK restores ONLINE",
          status == 200 and body.get("junction", {}).get("controller_status") == "ONLINE", str(body))

    # --- emergency telemetry arrival pre-empts ---
    ev3 = {"event_id": "smoke-004", "vehicle_id": "AMB-1", "vehicle_type": "EMERGENCY",
           "event_type": "VEHICLE_ARRIVED", "direction": "WEST", "sequence_no": 9}
    status, body = req("POST", "/api/telemetry/events", ev3)
    check("emergency vehicle arrival triggers preemption",
          status == 200 and body.get("junction", {}).get("mode") == "EMERGENCY", str(body))
    req("POST", f"/api/junctions/{jid}/commands", {"command": "RETURN_TO_AUTOMATIC"})

    # --- dynamic junction creation ---
    status, body = req("POST", "/api/junctions/", {"name": "Junction B", "initial_axis": "EW"})
    check("create Junction B dynamically",
          status in (200, 201) and body.get("name") == "Junction B", str(body))

    # --- history filtering ---
    status, body = req("GET", f"/api/junctions/{jid}/history?event_type=VEHICLE_ARRIVED&limit=50")
    check("history filters by event_type",
          status == 200 and len(body) > 0
          and all(e["event_type"] == "VEHICLE_ARRIVED" for e in body), str(body)[:300])

    print(f"\n{passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
