#!/usr/bin/env python3
"""בקשת ייצוא מנועה — קבוע או לפי דרישה — מהסוכן של הרפת, דרך תור RobotJob.

הוראת בעלים (22/11/2026): תזמון משימות ייצוא מנועה הוא באחריות סוכן הרפת, קבוע או
לפי דרישה, כדי שהוספת רפתות בעתיד תהיה התקנה פשוטה. לכן אין משימה מתוזמנת של Windows
לייצוא: הסוכן שולח עבודה לתור, הראנר של אותה רפת מבצע, והרובוט המקומי (שכבר עבר
Test-NoaRobot) עושה את העבודה.

העבודה נקראת מהקובץ המותקן במחשב הרפת, ולכן אין תלות בקישור ציבורי ואין צורך להוריד
גרסה בכל בקשה — שדרוג הרובוט מתבצע בהתקנת הרפת בלבד.

שימוש:
  noa_export_request.py --report HerdData            # הדפסת הבקשה (dry run)
  noa_export_request.py --report HerdData --apply    # שליחה לתור
  noa_export_request.py --daily --apply              # כל משפחות הדוחות הרגילות
  noa_export_request.py --list                       # העבודות האחרונות של הרפת

כללים: אין לשלוח עבודה כפולה כשאותה עבודה עדיין ממתינה/רצה; אין לשלוח לרפת בלי
device רשום במרשם (fail-closed); כל עבודה נושאת farm_id מפורש.
"""
import os as _os
import sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import farm_context as fc

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_ROBOT = r"C:\AIShare\AutoCopy\NOA_Export_AllEvents_v23.ps1"
ESTIMATES_ROBOT = r"C:\AIShare\AutoCopy\NOA_Export_Estimates_v5.ps1"
DAILY_REPORTS = ["AllEvents", "HerdData", "DiagTreat", "Insem", "Calvings",
                 "Abortions", "Exits", "DryOff", "MilkReviews", "VetVisits"]
SCHEDULE_FILE = os.environ.get("BAKAI_EXPORT_SCHEDULE", "/app/.agents/farms/export_schedule.json")


def _req(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + (fc.token() or ""),
        "Content-Type": "application/json",
        "User-Agent": "bakai-noa-export/1.0 (curl-compatible)",
    })
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            return json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return {"error": e.read().decode()[:300], "status": e.code}


def device_for(fid):
    dev = (fc.farm(fid).get("device") or "").strip()
    if not dev:
        sys.exit("device חסר במרשם לרפת %s — אין לשלוח עבודה בלי מחשב רפת רשום" % fid)
    return dev


def wrapper(robot, mode, *extra):
    """עטיפה קטנה שמריצה את הרובוט המקומי ומחזירה את קוד היציאה שלו.

    extra — ארגומנטים נוספים לרובוט (23/11/2026, השלמה היסטורית): הם נכתבים
    אחרי -Report, למשל wrapper(robot, 'AllEvents', '-FromDigits 011025 -ToDigits 311225').
    אפשר להעביר מחרוזת אחת או כמה טוקנים. קריאה בלי extra מתנהגת בדיוק כמו קודם,
    ולכן כל הקריאות הקיימות (submit, אומדנים) ממשיכות לעבוד בלי שינוי.

    למה הארגומנטים בתוך העטיפה ולא בשדה args של RobotJob: הראנר מריץ
    `& <script_b64> $job.args`, והעטיפה היא סקריפט בלי param(), ולכן ארגומנטים
    בשדה args היו נבלעים ב-$args ולא מגיעים לרובוט.
    """
    parts = []
    if mode:
        parts.append("-Report %s" % mode)
    parts.extend(str(x) for x in extra if x not in (None, ""))
    arg = " ".join(parts)
    return ("$ErrorActionPreference='Continue'\n"
            "& '%s' %s *>&1 | ForEach-Object { Write-Host $_ }\n"
            "exit $LASTEXITCODE\n" % (robot, arg))


def pending_jobs(fid, dev):
    url = fc.entity_api("RobotJob", fid) + "?q=" + urllib.parse.quote(
        json.dumps({"farm_id": str(fid), "device": dev}))
    got = _req("GET", url)
    if isinstance(got, list):
        rows = got
    elif isinstance(got, dict):
        rows = got.get("data") or got.get("records") or []
    else:
        rows = []
    return [r for r in rows if (r.get("status") or "") in ("pending", "running", "claimed")]


def build_payload(fid, dev, robot, mode, note, extra="", script_name=None):
    """גוף ה-RobotJob. משמש גם את submit וגם תצוגת dry-run בכלים אחרים,
    כדי שמה שמדפיס ה-dry-run יהיה זהה למה שנשלח."""
    return {
        "kind": "run_ps",
        "status": "pending",
        "farm_id": str(fid),
        "device": dev,
        "script_name": script_name or ("noa_export_%s.ps1" % (mode or "daily")),
        "script_b64": base64.b64encode(wrapper(robot, mode, extra).encode()).decode(),
        "args": "",
        "note": note or ("ייצוא נועה %s · %s" % (mode or "daily", fid)),
    }


def submit(fid, dev, robot, mode, note, apply_it, extra="", script_name=None):
    payload = build_payload(fid, dev, robot, mode, note, extra, script_name)
    print(json.dumps({k: (v[:60] + "..." if k == "script_b64" else v) for k, v in payload.items()},
                     ensure_ascii=False, indent=2))
    if not apply_it:
        print("\n(dry run — להוסיף --apply כדי לשלוח לתור)")
        return None
    busy = pending_jobs(fid, dev)
    if busy:
        print("\nכבר יש עבודה ממתינה/רצה במחשב הזה (%s) — לא נשלחה עבודה כפולה" % busy[0].get("id"))
        return busy[0].get("id")
    got = _req("POST", fc.entity_api("RobotJob", fid), payload)
    if got.get("error"):
        sys.exit("שליחת העבודה נכשלה: %s" % got["error"])
    print("\nנשלח לתור: %s" % got.get("id"))
    return got.get("id")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", help="מצב דוח בודד, למשל HerdData / Insem / VetVisits")
    ap.add_argument("--daily", action="store_true", help="כל משפחות הדוחות הרגילות, אחת-אחת")
    ap.add_argument("--estimates", choices=["cows", "bulls", "both"], help="ייצוא אומדנים (גנטיקה)")
    ap.add_argument("--robot", default=None, help="נתיב הרובוט במחשב הרפת")
    ap.add_argument("--device", default=None, help="דריסת מחשב הרפת (לא מומלץ)")
    ap.add_argument("--note", default="")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--farm", default=None)
    a = ap.parse_args()

    fid = fc.require_official(a.farm) if a.farm else fc.farm_id()
    dev = a.device or device_for(fid)

    if a.list:
        for r in pending_jobs(fid, dev):
            print("%s | %s | %s | %s" % (r.get("id"), r.get("status"), r.get("script_name"),
                                         (r.get("note") or "")[:50]))
        return

    if a.estimates:
        ps_robot = a.robot or ESTIMATES_ROBOT
        payload = wrapper(ps_robot, "-Only %s" % a.estimates)
        # העטיפה של אומדנים מקבלת -Only ולא -Report
        payload = ("$ErrorActionPreference='Continue'\n& '%s' -Only %s *>&1 | ForEach-Object { Write-Host $_ }\n"
                   "exit $LASTEXITCODE\n" % (ps_robot, a.estimates))
        job = {"kind": "run_ps", "status": "pending", "farm_id": str(fid), "device": dev,
               "script_name": "noa_export_estimates.ps1",
               "script_b64": base64.b64encode(payload.encode()).decode(), "args": "",
               "note": a.note or ("אומדנים %s · %s" % (a.estimates, fid))}
        print(json.dumps({k: (v[:60] + "..." if k == "script_b64" else v) for k, v in job.items()},
                         ensure_ascii=False, indent=2))
        if not a.apply:
            print("\n(dry run — להוסיף --apply)")
            return
        got = _req("POST", fc.entity_api("RobotJob", fid), job)
        print("\nנשלח לתור: %s" % (got.get("id") if not got.get("error") else got["error"]))
        return

    modes = DAILY_REPORTS if a.daily else ([a.report] if a.report else [])
    if not modes:
        sys.exit("צריך --report, --daily או --estimates (או --list)")
    robot = a.robot or DEFAULT_ROBOT
    for m in modes:
        submit(fid, dev, robot, m, a.note, a.apply)


if __name__ == "__main__":
    main()
