#!/usr/bin/env python3
"""noa_export_schedule.py — consumer for farms/export_schedule.json.

Owner rule (22/11/2026): a farm agent owns its NOA export timing. There is no
Windows scheduled task for exports; the agent queues a RobotJob, the farm's
runner executes it, and the local robot exports. This script turns the fixed
schedule in export_schedule.json into those jobs.

Usage:
    python3 noa_export_schedule.py --dry-run     # show what would be queued
    python3 noa_export_schedule.py               # queue due jobs
    python3 noa_export_schedule.py --farm 155100 --dry-run

Behaviour:
  * daily_reports at each of daily_times (e.g. 00:30, 12:30) — one job per slot,
    skipped if that slot was already queued today (state file) or the device
    already has a pending job.
  * estimates — once a week on the configured weekday/time, modes cows+bulls.
  * reports_list — every N days at the configured time.
  * Exit 0 always unless the schedule file is unreadable (exit 2), so a quiet
    run never looks like a failure to the caller.
"""
import argparse
import datetime
import json
import os
import sys

_here = os.path.dirname(os.path.abspath(__file__))
if _here not in sys.path:
    sys.path.insert(0, _here)

import farm_context as fc          # noqa: E402
import noa_export_request as ner   # noqa: E402

IL = datetime.timezone(datetime.timedelta(hours=2), "IL")   # Asia/Jerusalem (IST)
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def now_il():
    try:
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo("Asia/Jerusalem"))
    except Exception:
        return datetime.datetime.now(IL)


def load_schedule(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def state_path(farm_id):
    d = os.path.join("/app/.agents/farms", str(farm_id))
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "export_schedule_state.json")


def load_state(farm_id):
    p = state_path(farm_id)
    if not os.path.exists(p):
        return {}
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(farm_id, state):
    p = state_path(farm_id)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def slot_datetime(now, hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    return now.replace(hour=h, minute=m, second=0, microsecond=0)


def due_slots(now, times, window_min=90):
    """Slots whose time has passed today and are still inside the catch-up window."""
    out = []
    for t in times or []:
        st = slot_datetime(now, t)
        if st <= now and (now - st).total_seconds() <= window_min * 60:
            out.append((t, st))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--farm", help="farm id; default = active farm context")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--window", type=int, default=90,
                    help="catch-up window in minutes after a slot (default 90)")
    ap.add_argument("--schedule", default=ner.SCHEDULE_FILE)
    args = ap.parse_args()

    try:
        sched = load_schedule(args.schedule)
    except Exception as e:
        print(f"schedule unreadable: {e}", file=sys.stderr)
        return 2

    fid = str(args.farm or fc.farm_id())
    try:
        dev = ner.device_for(fid)
    except Exception as e:
        print(f"no device for farm {fid}: {e}", file=sys.stderr)
        return 2

    now = now_il()
    today = now.strftime("%Y-%m-%d")
    state = load_state(fid)
    state.setdefault("queued", {})
    perm = sched.get("permanent") or {}
    planned = []

    # ── daily report families ────────────────────────────────────────────
    fams = perm.get("daily_reports") or []
    for label, st in due_slots(now, perm.get("daily_times"), args.window):
        for fam in fams:
            key = f"daily:{today}:{label}:{fam}"
            if state["queued"].get(key):
                continue
            planned.append({"key": key, "robot": "events", "mode": fam,
                            "note": f"schedule {label} {fam}"})

    # ── weekly estimates ─────────────────────────────────────────────────
    est = perm.get("estimates") or {}
    if est.get("weekly") and est.get("time"):
        if WEEKDAYS[now.weekday()] == est["weekly"]:
            for label, st in due_slots(now, [est["time"]], args.window):
                for mode in est.get("modes") or ["cows"]:
                    key = f"estimates:{today}:{mode}"
                    if state["queued"].get(key):
                        continue
                    planned.append({"key": key, "robot": "estimates", "mode": mode,
                                    "note": f"weekly estimates {mode}"})

    # ── periodic reports list ────────────────────────────────────────────
    rl = perm.get("reports_list") or {}
    if rl.get("time"):
        every = int(rl.get("every_days") or 7)
        last = state.get("reports_list_last")
        days_since = None
        if last:
            try:
                days_since = (now.date() - datetime.date.fromisoformat(last)).days
            except Exception:
                days_since = None
        if days_since is None or days_since >= every:
            for label, st in due_slots(now, [rl["time"]], args.window):
                planned.append({"key": f"reports_list:{today}", "robot": "reports_list",
                                "mode": "", "note": "periodic reports list"})

    if not planned:
        print(f"nothing due (farm {fid}, {now:%d/%m %H:%M})")
        return 0

    # never stack a batch on a device that already has work in the queue
    if not args.dry_run:
        try:
            busy = ner.pending_jobs(fid, dev)
        except Exception:
            busy = []
        if busy:
            print(f"skip: device {dev} already has {len(busy)} pending job(s)")
            return 0

    # de-duplicate by key
    seen = set()
    queued = 0
    for p in planned:
        if p["key"] in seen:
            continue
        seen.add(p["key"])
        if args.dry_run:
            print(f"WOULD QUEUE {p['robot']} {p['mode']} -> {dev}  ({p['note']})")
            continue
        res = ner.submit(fid, dev, p["robot"], p["mode"], p["note"], apply_it=False)
        print(f"queued {p['robot']} {p['mode']} -> {dev}: {str(res)[:120]}")
        state["queued"][p["key"]] = now.isoformat()
        if p["robot"] == "reports_list":
            state["reports_list_last"] = today
        queued += 1
        save_state(fid, state)

    # keep the state file small: drop entries older than 10 days
    cutoff = (now - datetime.timedelta(days=10)).isoformat()
    state["queued"] = {k: v for k, v in state["queued"].items() if v >= cutoff}
    if not args.dry_run:
        save_state(fid, state)
    print(f"done: {queued} job(s) queued for farm {fid} on {dev}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
