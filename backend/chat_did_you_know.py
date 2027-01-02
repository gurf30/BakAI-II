"""BakAI-II Live Farm 'Did You Know?' (הידעת?) Trivia & CattleEye Video Generator for Chat Waiting UI.

Computes 100% real, verified, farm-isolated herd facts (oldest cow, lifetime/recorded milk,
weekly ECM champion, daily yield leader, historical single-day record, top genetic PI cow,
most common sire, youngest calf, rumination leader, persistence leader, twin calvings) and
attaches the cow's latest CattleEye mobility video URL (pre-warmed for 24h in cattleeye_video_cache).
"""
from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from typing import Any

from fastapi import APIRouter, Request
from psycopg2.extras import RealDictCursor

from backend.auth import require_farm_access, resolve_farm_db_conn

logger = logging.getLogger("bakai.did_you_know")

router = APIRouter(tags=["chat-did-you-know"])

_DYK_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}
_DYK_LOCK = threading.Lock()
_DYK_WARMING_FARMS: set[str] = set()
_DYK_TTL_SEC = 1800.0  # 30 minutes
_DYK_MAX_FARMS = 12


def _fmt_int(val: Any) -> str:
    try:
        return f"{int(round(float(val))):,}"
    except Exception:
        return str(val)


def _fmt_date_il(d: Any) -> str:
    if isinstance(d, (dt.date, dt.datetime)):
        return d.strftime("%d/%m/%Y")
    s = str(d or "")[:10]
    if len(s) == 10 and s[4] == "-" and s[7] == "-":
        return f"{s[8:10]}/{s[5:7]}/{s[0:4]}"
    return s


def _table_exists(cur, table_name: str) -> bool:
    cur.execute("SELECT to_regclass(%s) AS reg", (f"public.{table_name}",))
    row = cur.fetchone()
    return bool(row and row.get("reg"))


def _warm_featured_cattleeye_videos_async(farm_id: str, cow_tags: list[str]) -> None:
    if not cow_tags:
        return
    with _DYK_LOCK:
        if farm_id in _DYK_WARMING_FARMS:
            return
        _DYK_WARMING_FARMS.add(farm_id)

    def _worker() -> None:
        conn = None
        try:
            from backend.cattleeye_client import get_cow_video_url_for_farm

            conn = resolve_farm_db_conn(farm_id)
            warmed: dict[str, str] = {}
            for tag in cow_tags[:8]:
                try:
                    res = get_cow_video_url_for_farm(farm_id, tag, conn, force_refresh=False)
                    vurl = str((res or {}).get("video_url") or "").strip()
                    if vurl:
                        warmed[tag] = vurl
                except Exception:
                    continue
            if warmed:
                with _DYK_LOCK:
                    hit = _DYK_CACHE.get(farm_id)
                    if hit:
                        ts, items = hit
                        for it in items:
                            ct = str(it.get("cow_tag") or "")
                            if ct in warmed:
                                it["video_url"] = warmed[ct]
                                it["has_video"] = True
                        _DYK_CACHE[farm_id] = (ts, items)
        except Exception as exc:
            logger.debug("CattleEye DYK video prewarm skipped on %s: %s", farm_id, exc)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            with _DYK_LOCK:
                _DYK_WARMING_FARMS.discard(farm_id)

    threading.Thread(target=_worker, name=f"dyk-video-warm-{farm_id}", daemon=True).start()


def _compute_farm_did_you_know_items(farm_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    def _add(text: str, cow_tag: str | None = None) -> None:
        items.append({
            "text": text,
            "cow_tag": str(cow_tag).strip() if cow_tag else None,
            "has_video": False,
            "video_url": None,
        })

    conn = resolve_farm_db_conn(farm_id)
    missing_video_tags: list[str] = []
    try:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            has_noa_milk = _table_exists(cur, "noa_daily_milk")
            has_afi_lact = _table_exists(cur, "afimilk_lactation_daily")
            has_pedigree = _table_exists(cur, "cow_pedigree_merits")
            has_ce_obs = _table_exists(cur, "cattleeye_observations")
            has_ce_cache = _table_exists(cur, "cattleeye_video_cache")

            milk_union_parts: list[str] = []
            if has_noa_milk:
                milk_union_parts.append(
                    "SELECT farm_tag, milk_date AS d, MAX(milk_kg)::numeric AS kg FROM noa_daily_milk WHERE milk_kg > 0 AND milk_kg < 115 GROUP BY farm_tag, milk_date"
                )
            if has_afi_lact:
                milk_union_parts.append(
                    "SELECT farm_tag, report_date AS d, MAX(milk_kg)::numeric AS kg FROM afimilk_lactation_daily WHERE milk_kg > 0 AND milk_kg < 115 GROUP BY farm_tag, report_date"
                )

            milk_by_tag: dict[str, dict[str, Any]] = {}
            if milk_union_parts:
                union_sql = " UNION ALL ".join(milk_union_parts)
                cur.execute(
                    f"""
                    WITH raw_m AS ({union_sql}),
                    per_day AS (
                        SELECT farm_tag, d, MAX(kg) AS day_kg
                        FROM raw_m
                        GROUP BY farm_tag, d
                    ),
                    active_tags AS (
                        SELECT farm_tag FROM cattle_master_state WHERE herd_status = 'ACTIVE'
                    )
                    SELECT p.farm_tag,
                           ROUND(SUM(p.day_kg), 0) AS total_kg,
                           ROUND(MAX(p.day_kg), 1) AS peak_kg,
                           MIN(p.d) AS min_d,
                           COUNT(*) AS days_cnt
                    FROM per_day p
                    JOIN active_tags at ON at.farm_tag = p.farm_tag
                    GROUP BY p.farm_tag
                    """
                )
                for r in cur.fetchall():
                    milk_by_tag[str(r["farm_tag"])] = dict(r)

            # 1. Oldest active cow (& oldest active milking cow if different)
            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT a.farm_tag, a.birth_date, cms.current_group, cms.last_daily_yield,
                       COALESCE(ls.lactation, 0) AS lactation,
                       ROUND(((CURRENT_DATE - a.birth_date) / 365.25)::numeric, 1) AS age_years
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                  AND a.birth_date IS NOT NULL
                  AND a.birth_date > DATE '2008-01-01'
                  AND (a.sex IS NULL OR a.sex NOT IN ('ז', 'M'))
                ORDER BY a.birth_date ASC
                LIMIT 5
                """
            )
            oldest_rows = [dict(r) for r in cur.fetchall()]
            if oldest_rows:
                o0 = oldest_rows[0]
                tag0 = str(o0["farm_tag"])
                m0 = milk_by_tag.get(tag0)
                lact_part = f", תחלובה {o0['lactation']}" if int(o0.get("lactation") or 0) > 0 else ""
                if m0 and float(m0.get("total_kg") or 0) >= 5000:
                    min_yr = m0["min_d"].year if isinstance(m0.get("min_d"), (dt.date, dt.datetime)) else None
                    born_yr = o0["birth_date"].year if isinstance(o0.get("birth_date"), (dt.date, dt.datetime)) else None
                    since_txt = f" (מתועד במערכת מאז {min_yr})" if (min_yr and born_yr and min_yr > born_yr + 2) else ""
                    _add(
                        f"💡 הידעת? פרה #{tag0} היא הוותיקה ביותר ברפת — נולדה ב־{_fmt_date_il(o0['birth_date'])} "
                        f"(בת {o0['age_years']} שנים{lact_part}) והניבה עד כה כ־{_fmt_int(m0['total_kg'])} ק״ג חלב{since_txt}!",
                        cow_tag=tag0,
                    )
                else:
                    _add(
                        f"💡 הידעת? פרה #{tag0} היא הוותיקה ביותר ברפת — נולדה כבר ב־{_fmt_date_il(o0['birth_date'])} "
                        f"(בת {o0['age_years']} שנים{lact_part})!",
                        cow_tag=tag0,
                    )

                if not o0.get("last_daily_yield") or float(o0.get("last_daily_yield") or 0) <= 0:
                    milking_vet = next((x for x in oldest_rows[1:] if float(x.get("last_daily_yield") or 0) > 0), None)
                    if milking_vet:
                        mtag = str(milking_vet["farm_tag"])
                        mm = milk_by_tag.get(mtag)
                        milk_extra = f" וצברה כבר כ־{_fmt_int(mm['total_kg'])} ק״ג חלב מתועדים" if (mm and float(mm.get("total_kg") or 0) >= 10000) else ""
                        _add(
                            f"💡 הידעת? החולבת הוותיקה ביותר במכון כרגע היא פרה #{mtag} (ילידת {_fmt_date_il(milking_vet['birth_date'])}) — "
                            f"עדיין נותנת {float(milking_vet['last_daily_yield']):.1f} ק״ג חלב ליום{milk_extra}!",
                            cow_tag=mtag,
                        )

            # 2. Top cumulative recorded milk producer among active cows
            if milk_by_tag:
                top_life_tag, top_life = max(milk_by_tag.items(), key=lambda kv: float(kv[1].get("total_kg") or 0))
                if float(top_life.get("total_kg") or 0) >= 25000:
                    min_yr = top_life["min_d"].year if isinstance(top_life.get("min_d"), (dt.date, dt.datetime)) else ""
                    since_clause = f" מאז {min_yr}" if min_yr else ""
                    _add(
                        f"💡 הידעת? שיאנית החלב המצטבר המתועד בעדר הפעיל היא פרה #{top_life_tag} עם כ־{_fmt_int(top_life['total_kg'])} ק״ג חלב{since_clause}!",
                        cow_tag=top_life_tag,
                    )

                # 3. Highest single-day peak yield recorded among active cows
                eligible_peaks = [(t, v) for t, v in milk_by_tag.items() if 45.0 <= float(v.get("peak_kg") or 0) <= 105.0 and int(v.get("days_cnt") or 0) >= 20]
                if eligible_peaks:
                    pk_tag, pk_val = max(eligible_peaks, key=lambda kv: float(kv[1].get("peak_kg") or 0))
                    _add(
                        f"💡 הידעת? שיא התנובה היומי המתועד בעדר הפעיל שייך לפרה #{pk_tag}, שהגיעה ביום השיא שלה ל־{float(pk_val['peak_kg']):.1f} ק״ג חלב ביממה אחת!",
                        cow_tag=pk_tag,
                    )

            # 4. Current Weekly ECM champion & Daily Milk champion + Total Farm Daily Yield
            cur.execute(
                """
                SELECT a.farm_tag, cms.weekly_ecm, cms.last_daily_yield
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE' AND cms.weekly_ecm > 0
                ORDER BY cms.weekly_ecm DESC
                LIMIT 1
                """
            )
            ecm_champ = cur.fetchone()
            if ecm_champ:
                _add(
                    f"💡 הידעת? אלופת החמ״מ השבועי ברפת כרגע היא פרה #{ecm_champ['farm_tag']} "
                    f"עם ממוצע של {float(ecm_champ['weekly_ecm']):.1f} ק״ג חמ״מ ליום!",
                    cow_tag=str(ecm_champ["farm_tag"]),
                )

            cur.execute(
                """
                SELECT a.farm_tag, cms.last_daily_yield
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE' AND cms.last_daily_yield > 0 AND cms.last_daily_yield < 110
                ORDER BY cms.last_daily_yield DESC
                LIMIT 1
                """
            )
            day_champ = cur.fetchone()
            if day_champ and (not ecm_champ or str(day_champ["farm_tag"]) != str(ecm_champ["farm_tag"])):
                _add(
                    f"💡 הידעת? שיאנית החליבה ביממה האחרונה ברפת היא פרה #{day_champ['farm_tag']} עם {float(day_champ['last_daily_yield']):.1f} ק״ג חלב!",
                    cow_tag=str(day_champ["farm_tag"]),
                )

            cur.execute(
                """
                SELECT COUNT(*) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0) AS milk_cnt,
                       ROUND(SUM(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0)::numeric, 0) AS total_milk,
                       ROUND(AVG(last_daily_yield) FILTER (WHERE herd_status = 'ACTIVE' AND last_daily_yield > 0)::numeric, 1) AS avg_milk
                FROM cattle_master_state
                """
            )
            tot_row = cur.fetchone()
            if tot_row and int(tot_row.get("milk_cnt") or 0) >= 15 and float(tot_row.get("total_milk") or 0) > 0:
                _add(
                    f"💡 הידעת? {tot_row['milk_cnt']} החולבות הפעילות ברפת מפיקות כרגע יחד כ־{_fmt_int(tot_row['total_milk'])} ק״ג חלב ביממה "
                    f"(ממוצע {float(tot_row['avg_milk']):.1f} ק״ג לחולבת)!"
                )

            # 5. Youngest female calf in the active herd
            cur.execute(
                """
                SELECT a.farm_tag, a.birth_date, (CURRENT_DATE - a.birth_date) AS age_days
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                  AND a.birth_date IS NOT NULL
                  AND a.birth_date <= CURRENT_DATE
                  AND (CURRENT_DATE - a.birth_date) <= 45
                  AND (a.sex IS NULL OR a.sex IN ('נ', 'F'))
                ORDER BY a.birth_date DESC, a.farm_tag DESC
                LIMIT 1
                """
            )
            young = cur.fetchone()
            if young:
                ad = int(young["age_days"] or 0)
                age_str = "נולדה היום" if ad == 0 else ("בת יום אחד" if ad == 1 else f"בת {ad} ימים")
                _add(
                    f"💡 הידעת? בת הטיפוחים הצעירה ביותר בעדר היא עגלה #{young['farm_tag']} ({age_str}, נולדה ב־{_fmt_date_il(young['birth_date'])})!",
                    cow_tag=str(young["farm_tag"]),
                )

            # 6. Pedigree gems: Top Genetic PI score & Sire with most active daughters
            if has_pedigree:
                cur.execute(
                    """
                    SELECT p.farm_tag, ROUND(p.pi_score::numeric, 0) AS pi_val, p.sire_name
                    FROM cow_pedigree_merits p
                    JOIN cattle_master_state cms ON cms.farm_tag = p.farm_tag AND cms.herd_status = 'ACTIVE'
                    WHERE p.pi_score IS NOT NULL AND p.pi_score > 100
                    ORDER BY p.pi_score DESC
                    LIMIT 1
                    """
                )
                top_pi = cur.fetchone()
                if top_pi:
                    sire_note = f" (בת של הפר {top_pi['sire_name']})" if top_pi.get("sire_name") else ""
                    _add(
                        f"💡 הידעת? המובילה הגנטית בעדר לפי מדד הטיפוח הישראלי היא #{top_pi['farm_tag']}{sire_note} עם אינדקס טיפוח מרשים של +{_fmt_int(top_pi['pi_val'])}!",
                        cow_tag=str(top_pi["farm_tag"]),
                    )

                cur.execute(
                    """
                    SELECT p.sire_name, COUNT(*) AS daughters_cnt
                    FROM cow_pedigree_merits p
                    JOIN cattle_master_state cms ON cms.farm_tag = p.farm_tag AND cms.herd_status = 'ACTIVE'
                    WHERE COALESCE(TRIM(p.sire_name), '') <> ''
                    GROUP BY p.sire_name
                    HAVING COUNT(*) >= 5
                    ORDER BY daughters_cnt DESC
                    LIMIT 1
                    """
                )
                top_sire = cur.fetchone()
                if top_sire:
                    _add(
                        f"💡 הידעת? הפר המיוצג ביותר בעדר הפעיל כיום הוא \"{top_sire['sire_name']}\", עם {top_sire['daughters_cnt']} בנות פעילות ברפת!"
                    )

            # 7. Twin calvings & calf sex breakdown in the past 12 months
            cur.execute(
                """
                WITH calv_dedup AS (
                    SELECT DISTINCT ON (e.animal_uuid, e.event_date::date)
                        COALESCE(e.payload->'fields'->>'מס ולדות.', '') AS num_c,
                        COALESCE(TRIM(e.payload->'fields'->>'מין 1'), '') AS s1,
                        COALESCE(TRIM(e.payload->'fields'->>'מין 2'), '') AS s2
                    FROM events_ledger e
                    WHERE e.event_category = 'CALVING'
                      AND e.source_system = 'NOA_EVENTS'
                      AND e.event_date >= (CURRENT_DATE - INTERVAL '365 days')
                    ORDER BY e.animal_uuid, e.event_date::date, e.event_date DESC
                )
                SELECT
                    COUNT(*) FILTER (WHERE num_c = '2' OR s2 IN ('ז', 'נ')) AS twin_cnt,
                    (COUNT(*) FILTER (WHERE s1 = 'נ') + COUNT(*) FILTER (WHERE s2 = 'נ')) AS fem_cnt,
                    (COUNT(*) FILTER (WHERE s1 = 'ז') + COUNT(*) FILTER (WHERE s2 = 'ז')) AS male_cnt
                FROM calv_dedup
                """
            )
            tw = cur.fetchone()
            if tw:
                if int(tw.get("twin_cnt") or 0) >= 2:
                    _add(f"💡 הידעת? בשנה החולפת נרשמו ברפת {tw['twin_cnt']} המלטות תאומים!")
                fc, mc = int(tw.get("fem_cnt") or 0), int(tw.get("male_cnt") or 0)
                if (fc + mc) >= 20:
                    fpct = round((fc * 100.0) / (fc + mc), 1)
                    _add(f"💡 הידעת? ב־12 החודשים האחרונים נולדו ברפת {fc} עגלות נקבות מול {mc} זכרים ({fpct}% נקבות)!")

            # 8. Pregnant share & persistence champion
            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'lactation', '')::int AS lactation,
                        NULLIF(payload->>'days_in_milk', '')::int AS dim,
                        NULLIF(payload->>'days_pregnant', '')::int AS dpreg
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT
                    COUNT(*) FILTER (WHERE COALESCE(ls.lactation, 0) >= 1) AS adult_cows,
                    COUNT(*) FILTER (WHERE COALESCE(ls.lactation, 0) >= 1 AND COALESCE(ls.dpreg, 0) > 0) AS preg_cows
                FROM cattle_master_state cms
                LEFT JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                """
            )
            pr = cur.fetchone()
            if pr and int(pr.get("adult_cows") or 0) >= 20 and int(pr.get("preg_cows") or 0) > 0:
                ppct = round((int(pr["preg_cows"]) * 100.0) / int(pr["adult_cows"]), 1)
                _add(f"💡 הידעת? כרגע {pr['preg_cows']} מתוך {pr['adult_cows']} הפרות הבוגרות בעדר הפעיל נמצאות בהיריון מאומת ({ppct}%)!")

            cur.execute(
                """
                WITH latest_snap AS (
                    SELECT DISTINCT ON (animal_uuid)
                        animal_uuid,
                        NULLIF(payload->>'days_in_milk', '')::int AS dim
                    FROM events_ledger
                    WHERE event_category = 'HERD_SNAPSHOT'
                    ORDER BY animal_uuid, event_date DESC
                )
                SELECT a.farm_tag, ls.dim, cms.last_daily_yield
                FROM cattle_master_state cms
                JOIN animals a ON a.animal_uuid = cms.animal_uuid
                JOIN latest_snap ls ON ls.animal_uuid = cms.animal_uuid
                WHERE cms.herd_status = 'ACTIVE'
                  AND ls.dim >= 320
                  AND cms.last_daily_yield >= 26
                ORDER BY ls.dim DESC
                LIMIT 1
                """
            )
            pers = cur.fetchone()
            if pers:
                _add(
                    f"💡 הידעת? אלופת ההתמדה בתחלובה כרגע היא פרה #{pers['farm_tag']} — כבר {pers['dim']} ימים בחליבה ועדיין מניבה {float(pers['last_daily_yield']):.1f} ק״ג חלב ליום!",
                    cow_tag=str(pers["farm_tag"]),
                )

            # 9. Rumination champion of the past week
            if has_afi_lact:
                cur.execute(
                    """
                    SELECT l.farm_tag, ROUND(AVG(l.rumination_minutes)::numeric, 0) AS avg_rum
                    FROM afimilk_lactation_daily l
                    JOIN cattle_master_state cms ON cms.farm_tag = l.farm_tag AND cms.herd_status = 'ACTIVE'
                    WHERE l.report_date >= (CURRENT_DATE - INTERVAL '7 days')
                      AND l.rumination_minutes BETWEEN 360 AND 760
                    GROUP BY l.farm_tag
                    HAVING COUNT(*) >= 4
                    ORDER BY avg_rum DESC
                    LIMIT 1
                    """
                )
                rum = cur.fetchone()
                if rum:
                    hrs = round(float(rum["avg_rum"]) / 60.0, 1)
                    _add(
                        f"💡 הידעת? אלופת הרוגע והעלאת הגרה השבוע ברפת היא פרה #{rum['farm_tag']}, שמעלה גרה בממוצע {_fmt_int(rum['avg_rum'])} דקות ביממה (כ־{hrs} שעות ביום)!",
                        cow_tag=str(rum["farm_tag"]),
                    )

            # 10. Attach CattleEye video availability & cached signed URLs for featured cows
            featured_tags = sorted({str(it["cow_tag"]) for it in items if it.get("cow_tag")})
            if has_ce_obs and featured_tags:
                cur.execute(
                    "SELECT DISTINCT farm_tag FROM cattleeye_observations WHERE farm_tag = ANY(%s)",
                    (featured_tags,),
                )
                observed_set = {str(r["farm_tag"]) for r in cur.fetchall() if r.get("farm_tag")}
                cached_urls: dict[str, str] = {}
                if has_ce_cache and observed_set:
                    cur.execute(
                        """
                        SELECT cow_number, video_url
                        FROM cattleeye_video_cache
                        WHERE farm_id = %s
                          AND cow_number = ANY(%s)
                          AND expires_at > (NOW() + INTERVAL '10 minutes')
                        """,
                        (farm_id, list(observed_set)),
                    )
                    cached_urls = {str(r["cow_number"]): str(r["video_url"]) for r in cur.fetchall() if r.get("video_url")}

                for it in items:
                    ct = str(it.get("cow_tag") or "")
                    if ct and ct in observed_set:
                        it["has_video"] = True
                        if ct in cached_urls:
                            it["video_url"] = cached_urls[ct]
                        elif ct not in missing_video_tags:
                            missing_video_tags.append(ct)

    except Exception as exc:
        logger.warning("Did-you-know computation warning on farm %s: %s", farm_id, exc)
    finally:
        conn.close()

    if missing_video_tags:
        _warm_featured_cattleeye_videos_async(farm_id, missing_video_tags)
    return items


def get_farm_did_you_know_items(farm_id: str) -> list[dict[str, Any]]:
    fid = str(farm_id or "0320013").strip()
    if fid.upper() == "MAIN":
        fid = "0320013"
    now_m = time.monotonic()
    with _DYK_LOCK:
        hit = _DYK_CACHE.get(fid)
        if hit and (now_m - hit[0]) < _DYK_TTL_SEC:
            return [dict(x) for x in hit[1]]

    items = _compute_farm_did_you_know_items(fid)
    with _DYK_LOCK:
        if len(_DYK_CACHE) >= _DYK_MAX_FARMS:
            oldest_k = min(_DYK_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _DYK_CACHE.pop(oldest_k, None)
        _DYK_CACHE[fid] = (now_m, items)
    return [dict(x) for x in items]


def get_farm_did_you_know_facts(farm_id: str) -> list[str]:
    return [str(x["text"]) for x in get_farm_did_you_know_items(farm_id) if x.get("text")]


@router.get("/api/farms/{farm_id}/chat/did-you-know")
def api_get_farm_did_you_know(farm_id: str, request: Request):
    require_farm_access(request, farm_id)
    items = get_farm_did_you_know_items(farm_id)
    return {
        "ok": True,
        "farm_id": farm_id,
        "facts": [it["text"] for it in items],
        "items": items,
    }
