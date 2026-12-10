#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""farm_context.py — הקשר רפת לכל סקריפט בקאי (v3.0, 01/11/2026).

מודל: אפליקציה אחת לכל מודול, משותפת לכל הרפתות. אין עותק אפליקציה לרפת.
ההפרדה בין רפתות היא בנתונים (farm_id בכל רשומה) ובקישור (farm context באפליקציה),
לא בהעתקת אפליקציות. לכן:
  - app_id(key)  → מזהה האפליקציה המשותפת של המודול (זהה לכל הרפתות)
  - scope()      → מסנן farm_id לכל שאילתא
  - stamp(rec)   → חותם farm_id על רשומה לפני כתיבה
  - verify(rec)  → חוסם קריאה/כתיבה של רשומה של רפת אחרת
  - link(key)    → הקישור הפר-רפתי לאפליקציה (myfarm במקום עותק נפרד)

הרפת הנוכחית נקבעת ב-BAKAI_FARM_ID בלבד. אין ברירת מחדל שקטה: אם המשתנה חסר
והמרשם לא התיר במפורש ברירת מחדל (allow_implicit_default), הקריאה נכשלת בקול.
זו התנהגות fail-closed בכוונה — ברירת מחדל שקטה היא דרך לכתוב נתונים ברפת הלא נכונה.
מזהה הרפת הרשמי הוא מספר הרפת ממועצת החלב, והוא ה-farm_id שנכתב בנתונים ובקישור.
alias (כמו gurfinkel) נתמך לקריאה אחורה בלבד.
"""

import json
import os

FARMS_DIR = os.environ.get("BAKAI_FARMS_DIR", "/app/.agents/farms")
REGISTRY = os.path.join(FARMS_DIR, "registry.json")
SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_cache = None


class FarmContextError(RuntimeError):
    """הקשר רפת חסר או שגוי — לא ממשיכים בלעדיו."""


def _registry():
    global _cache
    if _cache is None:
        if not os.path.exists(REGISTRY):
            raise FarmContextError(
                "אין מרשם רפתות ב-%s. צור אותו עם הרפת הזאת בלבד, למשל:\n"
                '{"schema_version": 1, "default_farm": "<farm_id>", "allow_implicit_default": false,\n'
                ' "farms": {"<farm_id>": {"farm_id": "<farm_id>", "alias": "<alias>", "name": "<name>"}}}\n'
                "אל תיצור עותק מהמרשם של רפת אחרת." % REGISTRY)
        with open(REGISTRY, encoding="utf-8") as fh:
            _cache = json.load(fh)
    return _cache


def _implicit_default_allowed():
    return bool(_registry().get("allow_implicit_default"))


def _default_farm():
    """ברירת מחדל מותרת רק כשהמרשם מתיר אותה במפורש (סוכן הפיתוח)."""
    reg = _registry()
    if not _implicit_default_allowed():
        raise FarmContextError(
            "BAKAI_FARM_ID לא מוגדר, והמרשם (%s) אוסר ברירת מחדל שקטה. "
            "הגדר BAKAI_FARM_ID למספר הרפת הרשמי." % REGISTRY)
    if not reg.get("default_farm"):
        raise FarmContextError("מרשם הרפתות אינו מגדיר default_farm")
    return reg["default_farm"]


def is_official(ident):
    """האם המזהה הוא מספר רפת רשמי (ספרות בלבד)."""
    return bool(ident) and str(ident).isdigit()


def resolve(ident):
    """מקבל מספר רשמי, alias או None ומחזיר את המפתח הקנוני במרשם."""
    farms = _registry()["farms"]
    if ident in (None, ""):
        ident = _default_farm()
    ident = str(ident)
    if ident in farms:
        return ident
    for key, f in farms.items():
        if (f.get("alias") or "").lower() == ident.lower():
            return key
    raise FarmContextError(f"רפת לא מוכרת במרשם: {ident} (קובץ: {REGISTRY})")


def farm_id():
    """המזהה הקנוני של הרפת הפעילה — מספר רפת רשמי ממועצת החלב."""
    return resolve(os.environ.get("BAKAI_FARM_ID") or _default_farm())


def explicit_farm(cli_farm=None):
    """הרפת שחייבים לבקש אותה במפורש — אין ברירת מחדל.

    מקורות: --farm בשורת הפקודה, או BAKAI_FARM_ID. אם שניהם ניתנו והם שונים — סתירה.
    אם אף אחד לא ניתן — FarmContextError, גם כשהמרשם מתיר ברירת מחדל שקטה:
    ההיתר שבמרשם נועד לקריאה בפיתוח, לא לכתיבת נתונים. ברירת מחדל שקטה היא
    בדיוק הדרך שבה סנכרון "של אבידן" כתב בפועל ל-320013.
    """
    env = str(os.environ.get("BAKAI_FARM_ID") or "").strip()
    cli = "" if cli_farm in (None, "") else str(cli_farm).strip()
    if cli and env and resolve(cli) != resolve(env):
        raise FarmContextError("סתירת רפת: --farm=%s אבל BAKAI_FARM_ID=%s" % (cli, env))
    ident = cli or env
    if not ident:
        raise FarmContextError(
            "לא צוינה רפת: העבר --farm <farm_id> או הגדר BAKAI_FARM_ID. "
            "אין ברירת מחדל — סקריפט כותב חייב לדעת לאיזו רפת הוא כותב.")
    return resolve(ident)


def bind_farm(ident):
    """קובע את הרפת הפעילה לתהליך הזה, אחרי אימות שהיא מוכרת במרשם."""
    fid = resolve(ident)
    os.environ["BAKAI_FARM_ID"] = fid
    return fid


def _ident(fid=None):
    """fid מפורש, אחרת הרפת הפעילה (כולל BAKAI_FARM_ID), אחרת ברירת המחדל."""
    return farm_id() if fid is None else resolve(fid)


def farm(fid=None):
    return _registry()["farms"][_ident(fid)]


def list_farms():
    return sorted(_registry()["farms"])


def all_farms():
    """לסוכן הפיתוח בלבד."""
    return _registry()["farms"]


def farm_key(fid=None):
    """alias אנושי לתאימות לאחור. לא משמש כמזהה נתונים."""
    return farm(fid).get("alias") or farm_id()


def official_id(fid=None):
    """מספר הרפת הרשמי. נדרש לכל רשומת נתונים חדשה."""
    f = farm(fid)
    oid = f.get("official_id") or (f.get("farm_id") if is_official(f.get("farm_id")) else None)
    if not oid:
        raise KeyError(f"לרפת {farm_key(fid)} אין מספר רפת רשמי ממועצת החלב")
    return str(oid)


def require_official(fid=None):
    """שער קליטה: רפת בלי מספר רשמי לא נכנסת לנתונים משותפים."""
    return official_id(fid)


# ---------- בידוד נתונים ----------

def scope(fid=None):
    """מסנן השאילתות: farm_id של הרפת הפעילה (מספר רשמי). נדרש מספר רשמי."""
    return {"farm_id": official_id(fid)}


# ---------- מודולים (אפליקציות משותפות) ----------

# מפת מודולים מובנית: מזהי האפליקציות המשותפות הם תשתית ולא זהות רפת,
# ולכן אינם צריכים להופיע במרשם של כל רפת. מרשם יכול לדרוס כל מודול בנפרד.
# 'portal' אינו כאן בכוונה: הוא אתר של רפת מסוימת, ולכן חייב לבוא מהמרשם.
DEFAULT_MODULES = {
    "bakai_core": {"app_id": "6aa3caed61b14a3210cb99b8", "size": "core"},
    "vet": {"app_id": "6ab7ef550a2a3e54bdcf8264", "size": "core"},
    "insem": {"app_id": "6ac880ccd99e9d992f264784", "size": "core"},
    "cowcard": {"app_id": "6ad235e091360d67168a0cfd", "size": "core"},
    "milk_lab": {"app_id": "6abf78aaa80c09f121399f8d", "size": "module"},
    "trim": {"app_id": "6abd1727239b9330240bc823", "size": "module"},
    "injections": {"app_id": "6aa552419a90d78e1918f6b5", "size": "module"},
}


def _module_map():
    merged = {k: dict(v) for k, v in DEFAULT_MODULES.items()}
    for key, mod in (_registry().get("modules") or {}).items():
        merged.setdefault(key, {}).update(mod)
    return merged


def modules():
    return _module_map()


def module(key):
    mods = _module_map()
    if key not in mods:
        raise FarmContextError(
            "מודול '%s' אינו מוכר ואינו מובנה. אם הוא אתר של הרפת, הגדר אותו ב-modules שבמרשם %s." % (key, REGISTRY))
    return mods[key]


def enabled(key, fid=None):
    if key == "bakai_core":
        return True  # אפליקציית הליבה היא תשתית, בכל רפת
    mods = farm(fid).get("enabled_modules")
    return True if mods is None else key in mods


def app_id(key, fid=None):
    """מזהה האפליקציה המשותפת של המודול. זהה לכל הרפתות שבהן המודול מופעל."""
    if not enabled(key, fid):
        raise KeyError(f"המודול '{key}' אינו מופעל ברפת {fid or farm_id()}")
    return module(key)["app_id"]


def apps(fid=None):
    return {k: module(k)["app_id"] for k in modules() if enabled(k, fid)}


def path(key, fid=None):
    """נתיב עבודה מקומי של הרפת (אחסון זמני של קבצים שהורדו).

    הנתיבים במרשם מתארים את מחשב הרפת (Windows). כשאין לנו נתיב מוגדר,
    או כשהנתיב אינו קיים ואינו ניתן ליצירה במכונה הזו (למשל ייבוא שמבוצע
    מהמרכז), נופלים לתיקיית עבודה מקומית של אותה רפת - ולא לנתיב של רפת
    אחרת. זו הסיבה שייבוא לדוח העדר לא רץ: נתיבי 155100 היו ריקים.
    """
    ident = fid or farm_id()
    paths = farm(ident).get("paths") or {}
    configured = paths.get(key)
    if configured:
        try:
            os.makedirs(configured, exist_ok=True)
            return configured
        except Exception:
            pass
    alias = (farm(ident).get("alias") or str(ident))
    fallback = os.path.join(SKILL_ROOT, "data", "farms", alias, "work", key)
    os.makedirs(fallback, exist_ok=True)
    return fallback


def db_path(fid=None, strict=False):
    """נתיב מסד הנתונים של הרפת.

    strict=True (חובה בכל סקריפט שכותב נתונים): אסור ליפול לנתיב המשותף
    data/herd_milk.db כשאין 'db' במרשם, ואסור שמסד של רפת אחת ייפתר למסד של
    רפת אחרת. שתי הדרכים האלה הן איך שסנכרון "של אבידן" קרא וכתב בפועל את
    הנתונים של 320013.
    """
    ident = _ident(fid)
    rel = farm(ident).get("db")
    if not rel:
        if strict:
            raise FarmContextError(
                "לרפת %s אין 'db' במרשם (%s). בכתיבת נתונים אין נפילה שקטה לנתיב "
                "המשותף data/herd_milk.db — הוסף 'db' לרשומת הרפת." % (ident, REGISTRY))
        rel = "data/herd_milk.db"
    full = rel if os.path.isabs(rel) else os.path.join(SKILL_ROOT, rel)
    full = os.path.abspath(full)
    if strict:
        _assert_db_owner(full, ident)
    else:
        os.makedirs(os.path.dirname(full), exist_ok=True)
    return full


def _assert_db_owner(full, ident):
    """מסד נתונים הוא גבול הרפת (ל-noa_events אין farm_id). מסלול של רפת אחרת נחסם."""
    real = os.path.realpath(full)
    reg = _registry()
    for other, f in reg.get("farms", {}).items():
        if other == ident:
            continue
        orel = f.get("db") or "data/herd_milk.db"
        ofull = orel if os.path.isabs(orel) else os.path.join(SKILL_ROOT, orel)
        if os.path.realpath(ofull) == real:
            raise FarmContextError(
                "חסימת בידוד רפת: מסד הנתונים של %s (%s) זהה לזה של %s." % (ident, real, other))
    legacy = os.path.realpath(os.path.join(SKILL_ROOT, "data", "herd_milk.db"))
    if real == legacy and str(ident) != str(reg.get("default_farm")):
        raise FarmContextError(
            "חסימת בידוד רפת: %s נפתר לנתיב המשותף data/herd_milk.db של רפת ברירת המחדל." % ident)
    return True


def token(fid=None):
    env_name = (farm(fid).get("secrets") or {}).get("deploy_token_env") or "BASE44_DEPLOY_TOKEN"
    return os.environ.get(env_name) or os.environ.get("BASE44_SERVICE_TOKEN")


# ---------- קישור פר רפת ----------

def site(key, fid=None):
    """כתובת האתר של המודול. לרפת הראשית זו הכתובת הנקייה."""
    f = farm(fid)
    link = (f.get("links") or {}).get(key)
    if link:
        return link
    base = module(key).get("site") or ""
    if not base:
        return ""
    if f.get("primary"):
        return base
    if not (f.get("official_id") or is_official(f.get("farm_id"))):
        raise KeyError(f"לרפת {farm_key(fid)} אין מספר רפת רשמי — אין קישור פר-רפת")
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}farm={f.get('official_id') or f.get('farm_id')}"


def link(key, fid=None):
    """קישור מוכן לשימוש לאפליקציה של המודול בהקשר הרפת הנוכחית."""
    return site(key, fid)


def known_sites(fid=None):
    out = {k: v for k, v in ((k, module(k).get("site")) for k in modules()) if v}
    for k, v in (farm(fid).get("links") or {}).items():
        out[k] = v
    return out


# ---------- אכיפת בידוד לפי נתונים ----------

def stamp(rec, fid=None):
    """חותם farm_id רשמי על רשומה לפני כתיבה. רשומה של רפת אחרת נדחית.

    תאימות: רשומה ותיקה שחתומה ב-alias של אותה רפת מתקבלת ומתוקנת למספר הרשמי.
    """
    want = official_id(fid)
    have = rec.get("farm_id")
    if have not in (None, "", want):
        if str(have).lower() != str(farm_key(fid)).lower():
            raise PermissionError(f"חסימת בידוד רפת: רשומה של '{have}' לא תיכתב על ידי '{want}'")
    rec = dict(rec)
    rec["farm_id"] = want
    return rec


def legacy_farm():
    """הרפת שאליה מיוחסות רשומות ותיקות בלי farm_id (הרפת שלפני ריבוי הרפתות)."""
    return str(_registry().get("default_farm") or "320013")


def is_mine(rec, fid=None):
    """האם הרשומה שייכת לרפת הזו. רשומה ותיקה בלי farm_id נחשבת של legacy_farm()."""
    want = official_id(fid)
    have = rec.get("farm_id")
    if have in (None, ""):
        have = legacy_farm()
    return str(have) == want or str(have).lower() == str(farm_key(fid)).lower()


def verify(rec, fid=None):
    """קריאה של רשומת רפת אחרת נחסמת. alias של אותה רפת מתקבל."""
    want = official_id(fid)
    have = rec.get("farm_id")
    if have in (None, ""):
        raise PermissionError(f"חסימת בידוד רפת: רשומה ללא farm_id אינה של '{want}'")
    if str(have) != want and str(have).lower() != str(farm_key(fid)).lower():
        raise PermissionError(f"חסימת בידוד רפת: רשומה של '{have}' אינה של '{want}'")
    return True


def assert_own(app, fid=None):
    """מאמת שהמזהה הוא מודול מוכר ומופעל ברפת הנוכחית."""
    for key, mod in modules().items():
        if mod["app_id"] == app:
            if not enabled(key, fid):
                raise PermissionError(f"המודול '{key}' אינו מופעל ברפת {fid or farm_id()}")
            return True
    raise PermissionError(f"חסימת בידוד: {app} אינו מודול מוכר במרשם")


def guard(key, fid=None):
    app = app_id(key, fid)
    assert_own(app, fid)
    return app


# ---------- מרחב העלאות (FarmFile) ----------

def upload_folder(folder, fid=None):
    """שם התיקייה שבו מאוחסנים קבצי הרפת בבנק הקבצים המשותף (FarmFile).

    רפת ברירת המחדל שומרת על שמות התיקיות הקיימים (AFIShare/NOAShare/...).
    כל רפת אחרת מקבלת קידומת '<farm_id>/', כדי שאותו endpoint העלאה ואותה
    ישות לא יערבבו קבצים של רפתות שונות. זו הפרדת הזהות בצד הקריאה, בלי
    לגעת בפונקציית ההעלאה.
    """
    folder = (folder or "").strip("/")
    ident = _ident(fid)
    # ברירת המחדל של המרשם (אם הוגדרה) שומרת על שמות התיקיות הקיימות.
    # לא קוראים ל-_default_farm() כשהוא אסור: מרשם שאוסר ברירת מחדל שקטה
    # החטיא את הבדיקה הזו גם כשה-BAKAI_FARM_ID היה מוגדר במפורש.
    reg = _registry()
    # התיקיות בלי קידומת שייכות לרפת של המרכז בלבד. מרשם של סוכן רפת מצהיר
    # על הרפת שלו כ-default_farm, ואסור שזה יגרום לו לקרוא/לכתוב בתיקייה
    # המשותפת — לכן החריגה דורשת הצהרה מפורשת (plain_upload_folders) או
    # מרשם מרכז שמתיר ברירת מחדל שקטה.
    plain_allowed = reg.get("plain_upload_folders")
    if plain_allowed is None:
        plain_allowed = bool(reg.get("allow_implicit_default"))
    if plain_allowed and reg.get("default_farm") and str(ident) == str(reg.get("default_farm")):
        return folder
    return f"{ident}/{folder}"


def split_upload_folder(folder):
    """מפרק שם תיקייה לקידומת רפת. מחזיר (farm_id, folder)."""
    folder = (folder or "").strip("/")
    if "/" in folder:
        head, rest = folder.split("/", 1)
        if is_official(head):
            return head, rest
    return _default_farm(), folder


def known_app_ids():
    return {mod["app_id"]: key for key, mod in modules().items()}


if __name__ == "__main__":
    print(json.dumps({
        "farm": farm_id(), "name": farm().get("name"), "status": farm().get("status"),
        "modules_enabled": [k for k in modules() if enabled(k)],
        "apps": apps(), "db": db_path(),
        "links": {k: site(k) for k in apps()},
        "scope": scope(), "all_farms": list_farms(),
    }, ensure_ascii=False, indent=2))


# ---------- מסד נתונים פרטי לכל רפת ----------
# נתוני הרפת אינם נשמרים במרכז. לכל רפת אחסון פרטי משלה - באפליקציית
# הסוכן של אותה רפת (חשבון ומסד נתונים נפרדים). המרכז מחזיק קוד, גרסאות,
# מרשם, ידע משותף והודעות בלבד.
DEFAULT_DATA_APP = {
    "320013": "6afa09ef7336810507d8f19a",  # בקאי גורפינקל
    "155100": "6af9e6b9f2d42a42121058ec",  # בקאי אבידן
}

FARM_PRIVATE_ENTITIES = {
    "CowHealth", "CowDirectoryRow", "FarmTable", "FarmTableRow",
    "DailyInjectionTask", "AbortionTest", "VetVisitState",
    "CattleEyeReportState", "PrivateReport", "VideoUrlCache",
    "SyncNotifiedState", "InsemSyncState", "ExcelState",
    "MatingCriteriaSnapshot", "EstimatesExportState", "RobotJob",
    # 22/11/2026 — כל ישויות הפרה והתפעול הועברו למסד הפרטי של כל רפת.
    # כל סקריפט שקורא entity_api() עובר אוטומטית לאחסון של הרפת שלו.
    "HerdCow", "VisitCow", "VisitSuggestion", "CatchExtra",
    "CowEvent", "DistressCow", "VetVisit", "FarmFile",
    "CowCard", "CowEventLog", "CowGenetic", "CowInsemination",
    "CowLactation", "CowMilkDay",
    "MilkHerdCow", "SampleCandidate", "SamplingBatch", "SendLog", "SummonCriteria",
    "InjectionTask", "AllowedCow", "NoaDiagnosis",
    "InsemCandidate", "InsemResult", "InsemMessage", "InsemDayLog", "InsemSheet",
    "CowGenetics", "MatingResult", "MatingCriteria", "ChainAck", "ChainAlert", "ChainStatus", "Inseminator",
    "TrimTask", "TrimRound", "TrimRoundCow", "TrimResult", "TrimRules",
}
# RobotJob (תור העבודות של הראנר) עבר לאחסון הרפת ב-20/11/2026: ה-gateway robotJob
# קורא את apps_json.data_app מהמרשם ומגיש/מעדכן את התור באפליקציה של הרפת, והראנר
# עצמו לא שונה.
# RobotCommand נשאר בטבלה במרכז אך עם farm_id בכל פקודה, וסוכן רפת ניגש אליו רק דרך
# gateway ‏farmCommand (פונקציית command() שלמטה, מפתח רפת) — אין טוקן מרכז ואין
# סינון בצד הלקוח. FarmFile עבר לאחסון הרפת: uploadFarmFile כותב לרפת ו-farmFileRead
# קורא משם, עם נפילה למרכז רק לתקופת המעבר.


def data_app(fid=None):
    """מזהה האחסון הפרטי של הרפת. fail-closed: רפת בלי אחסון פרטי נכשלת."""
    f = farm(fid)
    app = f.get("data_app") or DEFAULT_DATA_APP.get(official_id(fid))
    if not app:
        raise RuntimeError("no private data store for farm %s" % official_id(fid))
    return app


def assert_private_store(fid=None):
    """אימות שאחסון הנתונים הפרטי של הרפת אינו משותף עם אחסון של רפת אחרת."""
    ident = _ident(fid)
    mine = data_app(ident)
    for other in _registry().get("farms", {}):
        if other == ident:
            continue
        try:
            theirs = data_app(other)
        except Exception:
            continue
        if theirs == mine:
            raise FarmContextError(
                "חסימת בידוד רפת: אחסון הנתונים של %s זהה לזה של %s (%s)." % (ident, other, mine))
    return mine


def command(action, fid=None, **kw):
    """תור הפקודות (RobotCommand) של הרפת דרך פונקציית המרכז farmCommand.

    הפקודות יושבות במרכז כי AutoCopy/NOA_Import_VetVisit במחשבי הרפת קוראים אותן
    משם, אבל לסוכן רפת אין הרשאה לישות. הפונקציה מזהה את הרפת לפי מפתח הרפת
    ומחזירה רק את הפקודות שלה, ולכן אין כאן טוקן מרכז ואין סינון בצד הלקוח.

    command('list', status='pending') / command('create', command_type='...', cows='...')
    """
    import urllib.request
    app = guard("bakai_core", fid)
    url = "https://base44.app/api/apps/%s/functions/farmCommand" % app
    payload = {"action": action}
    payload.update({k: v for k, v in kw.items() if v is not None})
    headers = {"Content-Type": "application/json", "User-Agent": "farm_context/command"}
    key = ""
    try:
        import farmfile as _ff
        key = _ff._farm_key()
    except Exception:
        key = ""
    tok = token(fid)
    if key:
        headers["x-farm-key"] = key
    elif tok:
        headers["Authorization"] = "Bearer " + tok
    req = urllib.request.Request(url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                                 headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode("utf-8") or "{}")


def entity_api(entity, fid=None):
    """כתובת ה-API של ישות: נתוני רפת מהאחסון הפרטי שלה, אחרת מהמרכז."""
    if entity in FARM_PRIVATE_ENTITIES:
        app = data_app(fid)
    else:
        app = guard("bakai_core", fid)
    return "https://base44.app/api/apps/%s/entities/%s" % (app, entity)
