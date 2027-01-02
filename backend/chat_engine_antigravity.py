"""
BakAI-II Antigravity SDK Chat Engine (Pilot / Side-by-Side Provider).

Wraps Google's official `google-antigravity` Python SDK (`Agent`, `LocalAgentConfig`,
`InlineSkill`, `CompactionConfig`, `SessionContinuationMode`) around BakAI-II's existing
database session store, farm memory, role-gated tools, and honesty post-processing.

Safety & Isolation:
  - Disables all built-in filesystem/shell tools (`VIEW_FILE`, `EDIT_FILE`, `RUN_COMMAND`, etc.)
    so farm users can never read server files or execute host commands.
  - Exposes ONLY BakAI-II's checked farm tools (plus Antigravity `SEARCH_WEB` / `READ_URL_CONTENT`
    / `FINISH`) with hard `farm_id` and role enforcement via `execute_v2_tool_checked`.
  - Requires `google-antigravity` installed + `GEMINI_API_KEY` configured (never uses personal
    Desktop/IDE OAuth subscriptions).
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import logging
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Any

logger = logging.getLogger("bakai.chat_antigravity")

_DEFAULT_AG_MODEL = "gemini-4-hydrogen"
_FALLBACK_AG_MODEL = "gemini-4-neon"
_AG_TIMEOUT_SEC = 75.0
_AG_MIN_FREE_MB = 135.0
_AG_SEMAPHORE_LOCK = threading.Lock()
_AG_SEMAPHORE: threading.BoundedSemaphore | None = None


def _get_ag_semaphore() -> threading.BoundedSemaphore:
    """Cap concurrent localharness subprocesses so 512MB Render Starter stays within RAM budget."""
    global _AG_SEMAPHORE
    with _AG_SEMAPHORE_LOCK:
        if _AG_SEMAPHORE is None:
            raw_max = (os.getenv("ANTIGRAVITY_MAX_CONCURRENT") or "").strip()
            if raw_max.isdigit() and int(raw_max) >= 1:
                slots = min(4, int(raw_max))
            else:
                lim_mb = None
                try:
                    from backend.fleet_health import get_server_runtime_stats

                    lim_mb = get_server_runtime_stats().get("limit_mb")
                except Exception:
                    lim_mb = None
                slots = 1 if (lim_mb is not None and float(lim_mb) <= 650.0) else 2
            _AG_SEMAPHORE = threading.BoundedSemaphore(slots)
        return _AG_SEMAPHORE


def _has_ram_headroom_for_harness() -> tuple[bool, str | None]:
    """Check whether container has enough headroom (~135MB) before launching localharness."""
    try:
        from backend.fleet_health import get_server_runtime_stats

        st = get_server_runtime_stats()
        free_mb = st.get("free_mb")
        used_pct = st.get("used_pct")
        if free_mb is not None and float(free_mb) < _AG_MIN_FREE_MB:
            return False, f"low_ram_free:{free_mb}MB"
        if used_pct is not None and float(used_pct) >= 76.0:
            return False, f"high_ram_pct:{used_pct}%"
    except Exception:
        pass
    return True, None


def _prune_old_session_dbs(save_dir: str, max_files: int = 24, max_age_sec: float = 86400.0) -> None:
    """Prevent tmpfs growth from accumulated Antigravity SQLite session DBs."""
    try:
        now = time.time()
        entries = []
        for fn in os.listdir(save_dir):
            if not fn.endswith(".db"):
                continue
            fp = os.path.join(save_dir, fn)
            try:
                st = os.stat(fp)
                if (now - st.st_mtime) > max_age_sec:
                    os.remove(fp)
                else:
                    entries.append((st.st_mtime, fp))
            except Exception:
                pass
        if len(entries) > max_files:
            entries.sort(key=lambda x: x[0])
            for _, old_fp in entries[:-max_files]:
                try:
                    os.remove(old_fp)
                except Exception:
                    pass
    except Exception:
        pass


def _build_model_target(ga_mod: Any, api_key: str, model_id: str) -> Any:
    """Build ModelTarget with calibrated ThinkingLevel for low latency and high accuracy."""
    raw_lvl = (os.getenv("ANTIGRAVITY_THINKING_LEVEL") or "").strip().upper()
    if not raw_lvl:
        raw_lvl = "LOW" if "hydrogen" in model_id else "MEDIUM"
    try:
        t_lvl = getattr(ga_mod.ThinkingLevel, raw_lvl, ga_mod.ThinkingLevel.MEDIUM)
        return ga_mod.ModelTarget(
            name=model_id,
            endpoint=ga_mod.GeminiAPIEndpoint(
                model=model_id,
                api_key=api_key,
                options=ga_mod.GeminiModelOptions(thinking_level=t_lvl),
            ),
        )
    except Exception:
        return model_id


def _json_type_to_py(type_name: Any) -> Any:
    t = str(type_name or "STRING").upper()
    if t == "INTEGER":
        return int
    if t == "NUMBER":
        return float
    if t == "BOOLEAN":
        return bool
    if t == "ARRAY":
        return list[Any]
    if t == "OBJECT":
        return dict[str, Any]
    return str


def _build_dairy_inline_skills(ga_mod: Any, farm_id: str, is_main_global: bool) -> list[Any]:
    """Build Dairy Farm Expert InlineSkills injected into Antigravity runtime."""
    InlineSkill = ga_mod.InlineSkill
    skills = [
        InlineSkill(
            name="bakai-research-verification",
            description=(
                "Deep dairy farm investigation methodology: combine PostgreSQL exploration, "
                "saved farm memory/reports, and live web search with strict anti-hallucination verification."
            ),
            content=(
                "=== פרוטוקול חקירה ואימות נתונים ===\n"
                "1. בכל שאלה על מבנה טבלאות/עמודות או לוחות פרים/פרוטוקולים: הפעל תחילה `get_farm_schema` ואז `run_farm_read_sql`.\n"
                "2. העדף שאילתת SQL מאוחדת אחת או שתיים (`JOIN` / `CTE`) במקום ריבוי שאילתות קטנות; טבלת `events_ledger` קטגוריית `EXIT` כוללת יעדי יציאה ותעודות משלוח (`payload->'fields'->>'יעד'`), ו־`cow_pedigree_merits` / `bull_catalog` כוללים פרטי אב וגזע.\n"
                "3. בדוק ידע מצטבר ודוחות קודמים דרך `recall_farm_knowledge`, `search_chat_memory`, ו־`get_latest_reports`.\n"
                "4. כשחסר מידע חיצוני (לוח פרים חדש משיאון, תקנים, תרופות, הזנה) — הפעל `web_search` ו־`fetch_web_page` לפני כל תשובה.\n"
                "5. לעולם אל תמציא מספרי פרות, כמויות, תאריכים או קישורי BakAI-II. להפקת קישור כניסה/כרטיס פרה/אפליקציה הפעל `create_farm_login_link`."
            ),
        ),
        InlineSkill(
            name="bakai-dairy-health-herd",
            description=(
                "Dairy herd metrics, freshness auditing, 24h milk vs single milking, FPR ketosis/acidosis, "
                "mastitis suspicion, CattleEye mobility/BCS, and hoof-care boundaries."
            ),
            content=(
                "=== מומחיות בריאות ותנובת עדר ===\n"
                "1. בדוק טריות מקורות (`check_farm_data_freshness`) בשאלות מצב עדר או בריאות עדכנית.\n"
                "2. הבדל בחדות בין `cattle_master_state.last_daily_yield` (תנובת 24 שעות) לבין `afimilk_daily_metrics.daily_yield` (חליבה בודדת).\n"
                "3. לחשדות קטוזיס (FPR > 1.4), חמצת (FPR < 1.0) וחשד לדלקת עטין — הפעל `analyze_cow_health_and_fpr`.\n"
                "4. לרשימות עדר עם ימי הריון/תנובה/יחס חמ\"מ הפעל `get_herd_yield_and_pregnancy`.\n"
                "5. **וידאו CattleEye של פרות (חיסכון בנתונים!):** סרטוני `CattleEye` קיימים במערכת אך צורכים הרבה נתונים — הפעל את `get_cow_cattleeye_video` ושלב `video_markdown` **אך ורק כשהמשתמש ביקש במפורש לראות סרטון / וידאו / צילום**, ואל תצרף או תציע סרטון מעצמך בשאלות רגילות. בנוסף, `cattleeye_observations.observed_at_utc` מאפשר לנתח אילו פרות צועדות יחד בקביעות ('חבורות') ביציאה מהחליבה.\n"
                "6. הקפד על המינוחים: 'תחלובה' (לא לקטציה), 'העלאת גרה' (לא רעייה), 'טילוף'/'נטלפה'."
            ),
        ),
        InlineSkill(
            name="bakai-repro-genetics",
            description=(
                "Fertility analytics, NOA_ALLEVENTS deduplication, sexed semen conception rates, "
                "calving sex distribution, pedigree merits, and bull selection."
            ),
            content=(
                "=== מומחיות פוריות, גנטיקה ושידוכים ===\n"
                "1. לכל שאלה על התעברות, זרמה ממוינת, שמירת היריון, הפלות או התפלגות זכרים/נקבות — הפעל `analyze_reproduction_and_calving_stats`.\n"
                "2. להסבר שידוך לפרה ספציפית הפעל `get_cow_mating_explanation`; להשוואת פרים שלוף מ־`bull_catalog`, `mating_criteria` ו־`mating_recommendations`.\n"
                "3. בשאילתות SQL על `events_ledger` לקטגוריות `INSEM`/`CALVING`/`ABORTION`, סנן תמיד `source_system = 'NOA_EVENTS'`."
            ),
        ),
        InlineSkill(
            name="bakai-proactive-advisor",
            description=(
                "Proactive dairy farm advisor: propose high-value operational improvements, updated reports, "
                "permanent portal system reports (save_farm_custom_app), and automated schedules/alerts (save_farm_schedule)."
            ),
            content=(
                "=== פרוטוקול יועץ רפת יוזם והצעות המשך ===\n"
                "1. **לאחר הגדרת/כיול דוח, כלל עבודה או סף התראה (או עדכון נתון שמשפיע על דוח שהוגדר בשיחה):** אל תעצור בתגובה פסיבית! הצע מיד צעדי המשך מעשיים:\n"
                "   • להפיק כעת את הדוח המעודכן המלא (או לייצא לקובץ אקסל/Word דרך `create_report_document`).\n"
                "   • להפוך את הדוח ל**דוח מערכת חי וקבוע בפורטל בקאי** באמצעות `save_farm_custom_app` (עם בלוק `data_table` המכיל `sql` חי — מופיע ככרטיס קבוע בפורטל הרפת עם חיפוש, הדפסה וייצוא CSV).\n"
                "   • להגדיר **תזמון אוטומטי או התראה תקופתית** באמצעות `save_farm_schedule` (יומי / שבועי / חודשי בשעון ישראל, עם `only_when_rows=True` להתראות חריגה כמו יונקים/פרות שחרגו מגיל יציאה או טיפול).\n"
                "2. **רעיונות לשיפור מהנתונים:** כשמתגלה פער רישום מול נעה, חריגת שושלת/שארות, או דפוס בריאות/תנובה/פוריות חריג — הוסף ביוזמתך רעיון קצר וממוקד לשיפור או בקרה אוטומטית.\n"
                "3. **כפתורי הצעות המשך לחיצים:** בסוף תשובה שבה יש 2–3 פעולות המשך מעשיות (לא בהודעות 'תודה' פשוטות), הוסף בלוק:\n"
                "<<<SUGGESTIONS>>>\n"
                "- 📊 תווית קצרה לכפתור | הבקשה המלאה בעברית לביצוע בלחיצה\n"
                "<<<END_SUGGESTIONS>>>\n"
                "(ללא שמות פונקציות באנגלית בתוך התוויות או הבקשות, ולעולם אל תציע יכולת שאינה קיימת כמו שידור העברות קבוצות לנעה)."
            ),
        ),
    ]
    if str(farm_id) == "155100" and not is_main_global:
        skills.append(
            InlineSkill(
                name="avidan-operations",
                description="Avidan farm (155100) heifer weighing, ADG, colostrum/serum Brix, and dry/heifer move rules.",
                content=(
                    "=== נוהלי משק אבידן (155100) ===\n"
                    "• להפקת דוח/טופס העברות יבשות או עגלות הפעל `generate_avidan_move_batch` והחזר את `worker_url` ישירות.\n"
                    "• לעולם אל תעטוף את `/app/avidan/move-forms` ב־`save_farm_custom_app` ואל תבטיח שידור העברות קבוצות לנעה.\n"
                    "• ספי אבידן: סרום נוגדנים תקין >= 5.7, בריקס קולוסטרום >= 23%."
                ),
            )
        )
    return skills


def _build_sdk_tools(
    raw_decls: list[dict[str, Any]],
    *,
    farm_id: str,
    session_id: str | None,
    user_role: str | None,
    is_main_global: bool,
    allowed_tools: frozenset[str] | None,
    local_tools: dict[str, Any],
    v2_write_action_tools: set[str],
    tools_used: list[str],
    successful_writes: list[str],
    ui_actions: list[dict[str, Any]],
    observed_tool_chunks: list[str],
    seen_calls: set[tuple[str, str]],
    on_emit: Any,
) -> list[Any]:
    """Generate clean async typed callables from BakAI JSON Schema tool declarations."""
    from backend.chat_engine_v2 import execute_v2_tool_checked

    hide_farm_id = user_role != "super_admin" and not is_main_global
    sdk_callables: list[Any] = []

    for decl in raw_decls:
        t_name = str(decl.get("name") or "").strip()
        if not t_name or t_name not in local_tools:
            continue
        t_desc = str(decl.get("description") or f"BakAI tool {t_name}").strip()
        params_schema = decl.get("parameters") or {}
        props = params_schema.get("properties") or {}
        req_set = set(params_schema.get("required") or [])

        sig_params: list[inspect.Parameter] = []
        annotations: dict[str, Any] = {"return": dict[str, Any]}
        doc_lines = [t_desc]

        # Put required parameters before optional parameters to satisfy Python Signature rules
        ordered_items = sorted(
            props.items(),
            key=lambda kv: (0 if kv[0] in req_set else 1, kv[0]),
        )
        for p_name, p_meta in ordered_items:
            if not p_name.isidentifier():
                continue
            if hide_farm_id and p_name == "farm_id":
                continue
            py_t = _json_type_to_py((p_meta or {}).get("type"))
            is_req = p_name in req_set
            annotations[p_name] = py_t if is_req else (py_t | None)
            default_val = inspect.Parameter.empty if is_req else None
            sig_params.append(
                inspect.Parameter(
                    p_name,
                    kind=inspect.Parameter.POSITIONAL_OR_KEYWORD,
                    default=default_val,
                    annotation=annotations[p_name],
                )
            )
            p_desc = str((p_meta or {}).get("description") or "").strip()
            if p_desc:
                doc_lines.append(f"  {p_name}: {p_desc}")

        def _factory(bound_name: str, bound_sig: inspect.Signature, bound_ann: dict[str, Any], bound_doc: str):
            async def _tool_wrapper(**kwargs: Any) -> dict[str, Any]:
                cleaned = {k: v for k, v in kwargs.items() if v is not None}
                if bound_name == "save_farm_schedule" and session_id:
                    cleaned.setdefault("target_session_id", str(session_id))

                def _run_sync() -> dict[str, Any]:
                    safe_res, _ = execute_v2_tool_checked(
                        bound_name,
                        cleaned,
                        farm_id=farm_id,
                        user_role=user_role,
                        is_main_global=is_main_global,
                        allowed_tools=allowed_tools,
                        local_tools=local_tools,
                        v2_write_action_tools=v2_write_action_tools,
                        tools_used=tools_used,
                        successful_writes=successful_writes,
                        ui_actions=ui_actions,
                        observed_tool_chunks=observed_tool_chunks,
                        seen_calls=seen_calls,
                        on_status=(lambda txt: on_emit({"type": "status", "text": txt})) if on_emit else None,
                    )
                    return safe_res if isinstance(safe_res, dict) else {"result": safe_res}

                return await asyncio.to_thread(_run_sync)

            _tool_wrapper.__name__ = bound_name
            _tool_wrapper.__qualname__ = bound_name
            _tool_wrapper.__doc__ = bound_doc
            _tool_wrapper.__signature__ = bound_sig
            _tool_wrapper.__annotations__ = bound_ann
            return _tool_wrapper

        sdk_callables.append(
            _factory(
                t_name,
                inspect.Signature(parameters=sig_params, return_annotation=dict[str, Any]),
                annotations,
                "\n".join(doc_lines),
            )
        )

    return sdk_callables


def _build_multimodal_prompt(ga_mod: Any, text_prompt: str, clean_atts: list[dict]) -> Any:
    """Convert text + uploaded images/PDFs/files into native Antigravity SDK prompt input."""
    if not clean_atts:
        return text_prompt

    from backend.chat_engine_v2 import _extract_attachment_prompt_parts

    parts: list[Any] = [text_prompt]
    for att in clean_atts:
        mime = str(att.get("mime_type") or "").lower()
        b64 = str(att.get("data_base64") or "")
        if mime.startswith("image/") and b64:
            try:
                parts.append(ga_mod.Image.from_bytes(base64.b64decode(b64), mime_type=mime))
                continue
            except Exception:
                pass
        if mime == "application/pdf" and b64:
            try:
                parts.append(ga_mod.Document.from_bytes(base64.b64decode(b64), mime_type="application/pdf"))
                continue
            except Exception:
                pass
        for ep in _extract_attachment_prompt_parts(att):
            if ep.get("type") == "text" and ep.get("text"):
                parts.append(str(ep["text"]))
    return parts if len(parts) > 1 else text_prompt


async def _run_antigravity_turn_async(
    *,
    ga_mod: Any,
    api_key: str,
    model_candidates: list[str],
    system_instructions: str,
    inline_skills: list[Any],
    sdk_tools: list[Any],
    save_dir: str,
    conv_id: str,
    prompt_payload: Any,
    q_text: str,
    history_blob: str,
    user_role: str | None,
    read_tools: set[str],
    tools_used: list[str],
    successful_writes: list[str],
    observed_tool_chunks: list[str],
    on_emit: Any,
    deadline_sec: float,
    allow_web: bool = True,
) -> tuple[str, str, dict[str, Any]]:
    """Run one Antigravity Agent turn (plus at most 1 automatic honesty repair if needed)."""
    from backend.ai_agent import _check_response_honesty, _has_positive_action_claim, _verify_bakai_url_and_code
    from backend.chat_engine_v2 import _BLIND_DENIAL_PHRASES, _is_ungrounded_farm_claim, extract_and_strip_suggestions

    is_ui_complaint = any(k in q_text for k in (
        "עדיין", "אין קישור", "לא מופיע כקישור", "לא נפתח", "חלון קופץ", "לא עובד", "לא מתוקן",
        "שבור", "לא תקין", "מציג שגיאה", "Not Found", "קישור לפורטל", "כפתור פורטל", "עדיין שם",
    ))
    is_bug_code_q = any(k in q_text for k in (
        "למה נוצר", "למה קרה", "למה נשלח", "למה הוזן", "למה האפליקציה", "שלא יקרה שוב", "לתקן את האפליקציה", "באג",
    ))

    BuiltinTools = ga_mod.BuiltinTools
    enabled_builtins = (
        [BuiltinTools.SEARCH_WEB, BuiltinTools.READ_URL_CONTENT, BuiltinTools.FINISH]
        if allow_web
        else [BuiltinTools.FINISH]
    )

    last_err: Exception | None = None
    for model_id in model_candidates:
        try:
            target = _build_model_target(ga_mod, api_key, model_id)
            cfg_kwargs: dict[str, Any] = {
                "system_instructions": system_instructions,
                "capabilities": ga_mod.CapabilitiesConfig(
                    enabled_tools=enabled_builtins,
                    enable_subagents=False,
                    tool_output_truncation_config=5000,
                ),
                "tools": sdk_tools,
                "inline_skills": inline_skills,
                "save_dir": save_dir,
                "conversation_id": conv_id,
                "session_continuation_mode": ga_mod.types.SessionContinuationMode.CREATE_OR_RESUME,
                "compaction_config": ga_mod.CompactionConfig(token_threshold=65000),
                "api_key": api_key,
            }
            if isinstance(target, str):
                cfg_kwargs["model"] = target
            else:
                cfg_kwargs["models"] = [target]
            cfg = ga_mod.LocalAgentConfig(**cfg_kwargs)

            t_start = time.monotonic()
            async with ga_mod.Agent(cfg) as agent:
                async def _consume(resp_obj: Any) -> str:
                    buf: list[str] = []
                    emitted_think = False
                    emitted_post_tool_think = False
                    prev_tools_len = len(tools_used)
                    async for ch in resp_obj.chunks:
                        cname = type(ch).__name__
                        if cname == "Thought" and on_emit:
                            if not emitted_think:
                                emitted_think = True
                                on_emit({"type": "status", "text": "מנתח את השאלה ומתכנן בדיקה..."})
                            elif len(tools_used) > prev_tools_len and not emitted_post_tool_think:
                                emitted_post_tool_think = True
                                prev_tools_len = len(tools_used)
                                on_emit({"type": "status", "text": "מעבד את הממצאים ומרכיב תשובה מסודרת..."})
                        elif cname == "ToolCall":
                            tc_name = str(getattr(ch, "name", "") or "")
                            if tc_name in ("search_web", "read_url_content") and tc_name not in tools_used:
                                tools_used.append(tc_name)
                                if on_emit:
                                    on_emit({"type": "status", "text": "מחפש וקורא מקורות ברשת..."})
                        elif cname == "Text":
                            buf.append(str(getattr(ch, "text", "") or ""))
                    return "".join(buf).strip()

                resp = await agent.chat(prompt_payload)
                raw_candidate = await asyncio.wait_for(_consume(resp), timeout=max(15.0, deadline_sec))
                candidate, turn_suggestions = extract_and_strip_suggestions(raw_candidate)

                # Lightweight single-shot honesty / ground-check loop inside same open Antigravity session
                if candidate and (time.monotonic() - t_start) < (deadline_sec - 12.0):
                    has_read = any(t in read_tools or t in ("search_web", "read_url_content") for t in tools_used)
                    has_write = len(successful_writes) > 0
                    observed_blob = "\n".join(observed_tool_chunks)

                    needs_repair_msg: str | None = None
                    if not has_read and not has_write and (
                        any(p in candidate for p in _BLIND_DENIAL_PHRASES)
                        or _is_ungrounded_farm_claim(candidate, q_text, history_blob)
                        or (is_ui_complaint and not tools_used)
                    ):
                        needs_repair_msg = (
                            "אימות חובה: הפעל כעת כלי בדיקה אמיתי (נתוני רפת / סכמה / זיכרון) "
                            "כדי לבדוק מה קיים בפועל לפני מתן תשובה."
                        )
                    else:
                        violation = _check_response_honesty(
                            candidate,
                            is_ui_or_repeat_complaint=is_ui_complaint,
                            has_action_tool=has_write,
                            is_bug_or_code_fix_q=(is_bug_code_q and user_role != "super_admin"),
                            observed_tool_text=observed_blob,
                        )
                        if not violation:
                            cand_urls = sorted(set(re.findall(
                                r"https?://bakai-ii-cloud\.onrender\.com[^\s)\"'>\]`<]+|/(?:app|chat|cow|portal-advanced)[^\s)\"'>\]`<]*",
                                candidate,
                            )))
                            for bu in cand_urls[:8]:
                                ok_u, err_u = _verify_bakai_url_and_code(bu)
                                if not ok_u:
                                    violation = f"invalid_bakai_url:{bu} ({err_u})"
                                    break
                        if not violation and _has_positive_action_claim(candidate) and not has_write:
                            violation = "false_action_claim"
                        if violation:
                            logger.info("Antigravity honesty check triggered on %s: %s", model_id, violation)
                            needs_repair_msg = (
                                f"תיקון אמינות ({violation}): אסור להמציא פעולה שלא בוצעה, אסור לנחש כתובת URL "
                                "(להנפקת קישור כניסה/כרטיס פרה הפעל `create_farm_login_link`), ואסור לצטט נתון שלא חזר מהכלים.\n"
                                f"הפק כעת מחדש את **התשובה המלאה למשתמש** עבור השאלה: \"{q_text}\" (בלי לענות 'הבנתי' — הצג ישירות את הנתונים המאומתים)."
                            )

                    if needs_repair_msg:
                        if on_emit:
                            on_emit({"type": "status", "text": "מאמת נתונים וקישורים מול הכלים..."})
                        rep = await agent.chat(needs_repair_msg)
                        raw_repaired = await asyncio.wait_for(_consume(rep), timeout=25.0)
                        repaired, rep_suggestions = extract_and_strip_suggestions(raw_repaired)
                        if repaired and not repaired.startswith("הבנתי"):
                            candidate = repaired
                            if rep_suggestions:
                                turn_suggestions = rep_suggestions
                            resp = rep

                um = getattr(resp, "usage_metadata", None)
                meta = {
                    "latency_sec": round(time.monotonic() - t_start, 2),
                    "suggestions": turn_suggestions,
                    "usage": {
                        "prompt_tokens": getattr(um, "prompt_token_count", None) if um else None,
                        "candidates_tokens": getattr(um, "candidates_token_count", None) if um else None,
                        "thoughts_tokens": getattr(um, "thoughts_token_count", None) if um else None,
                        "total_tokens": getattr(um, "total_token_count", None) if um else None,
                    },
                }
                return candidate, model_id, meta
        except Exception as exc:
            last_err = exc
            logger.warning("Antigravity SDK model %s failed: %s", model_id, exc)
            continue

    raise RuntimeError(f"All Antigravity SDK model attempts failed: {last_err}")


def ask_bakai_chat_antigravity(
    question: str,
    farm_id: str = "0320013",
    session_id: str | None = None,
    channel: str = "web",
    attachments: list[dict] | None = None,
    user_role: str | None = None,
    studio_mode: bool = False,
    on_event: Any = None,
    provider: str | None = None,
    app_context: dict[str, Any] | None = None,
    lang: str | None = None,
    *,
    owner_key: str | None = None,
    stateless: bool = False,
    allowed_tools: frozenset[str] | None = None,
    deadline_sec: float | None = None,
    extra_system_instruction: str | None = None,
) -> dict[str, Any]:
    """Execute one BakAI-II chat turn powered by Google Antigravity Python SDK."""
    from backend.ai_agent import _sanitize_attachments
    from backend.chat_engine_v2 import (
        _FRIENDLY_ERROR_MSG,
        _resolve_provider_models,
        ask_bakai_chat_v2,
        build_v2_tool_bundle,
        finalize_v2_assistant_turn,
        init_v2_session_and_prompt,
    )

    def _emit(ev: dict[str, Any]) -> None:
        if on_event:
            try:
                on_event(ev)
            except Exception:
                pass

    def _run_v2_fallback(reason: str, prebuilt_ctx: dict[str, Any] | None = None) -> dict[str, Any]:
        logger.warning("Antigravity falling back to native v2 on farm %s (%s)", farm_id, reason)
        _emit({"type": "status", "text": "עובר למנוע הגיבוי להשלמת התשובה..."})
        return ask_bakai_chat_v2(
            question=question,
            farm_id=farm_id,
            session_id=(prebuilt_ctx["session_id"] if prebuilt_ctx else session_id),
            channel=channel,
            attachments=attachments,
            user_role=user_role,
            studio_mode=studio_mode,
            on_event=on_event,
            provider="gemini",
            app_context=app_context,
            lang=lang,
            owner_key=owner_key,
            stateless=stateless,
            allowed_tools=allowed_tools,
            deadline_sec=deadline_sec,
            extra_system_instruction=extra_system_instruction,
            _force_native_v2=True,
            _prebuilt_ctx=prebuilt_ctx,
        )

    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return _run_v2_fallback("missing_gemini_api_key")

    try:
        import google.antigravity as ga_mod
    except ImportError as exc:
        return _run_v2_fallback(f"sdk_not_installed:{exc}")

    ram_ok, ram_reason = _has_ram_headroom_for_harness()
    if not ram_ok:
        return _run_v2_fallback(ram_reason or "ram_guard")

    sem = _get_ag_semaphore()
    if not sem.acquire(timeout=8.0):
        return _run_v2_fallback("semaphore_busy")

    try:
        clean_atts = _sanitize_attachments(attachments)
        q_text = (question or "").strip()
        if not q_text and clean_atts:
            q_text = "נתח את התמונה / לכידת המסך המצורפת."

        farm_id = str(farm_id or "0320013").strip()
        is_main_global = farm_id.upper() == "MAIN"
        if is_main_global and user_role != "super_admin":
            raise PermissionError("MAIN global chat context is restricted to super_admin")
        if is_main_global:
            farm_id = "MAIN"

        summary_candidates = _resolve_provider_models("gemini")
        ctx = init_v2_session_and_prompt(
            q_text=q_text,
            clean_atts=clean_atts,
            farm_id=farm_id,
            session_id=session_id,
            channel=channel,
            user_role=user_role,
            studio_mode=studio_mode,
            app_context=app_context,
            stateless=stateless,
            extra_system_instruction=extra_system_instruction,
            lang=lang,
            summary_candidates=summary_candidates,
            on_emit=_emit,
        )

        raw_decls, local_tools, v2_read_tools, v2_write_action_tools = build_v2_tool_bundle(
            farm_id=farm_id,
            user_role=user_role,
            is_main_global=is_main_global,
            allowed_tools=allowed_tools,
            owner_key=owner_key,
        )

        tools_used: list[str] = []
        successful_writes: list[str] = []
        ui_actions: list[dict[str, Any]] = []
        seen_calls: set[tuple[str, str]] = set()
        observed_tool_chunks: list[str] = []

        eff_session_id = ctx["session_id"]
        sdk_tools = _build_sdk_tools(
            raw_decls,
            farm_id=farm_id,
            session_id=eff_session_id,
            user_role=user_role,
            is_main_global=is_main_global,
            allowed_tools=allowed_tools,
            local_tools=local_tools,
            v2_write_action_tools=v2_write_action_tools,
            tools_used=tools_used,
            successful_writes=successful_writes,
            ui_actions=ui_actions,
            observed_tool_chunks=observed_tool_chunks,
            seen_calls=seen_calls,
            on_emit=_emit,
        )

        temp_conv_id = eff_session_id if (eff_session_id and len(eff_session_id) >= 32) else str(uuid.uuid4())
        save_dir = os.path.join(tempfile.gettempdir(), "bakai_antigravity_sessions", f"farm_{farm_id}")
        os.makedirs(save_dir, exist_ok=True)
        _prune_old_session_dbs(save_dir)
        db_file_exists = os.path.exists(os.path.join(save_dir, f"{temp_conv_id}.db"))

        sys_inst = ctx["system_prompt"]
        if not db_file_exists and ctx["recent_history_blob"]:
            sys_inst += "\n\n=== היסטוריית שיחה קודמת ממסד הנתונים ===\n" + ctx["recent_history_blob"]

        req_prov = str(provider or "antigravity").strip().lower()
        env_model = (os.getenv("ANTIGRAVITY_CHAT_MODEL") or _DEFAULT_AG_MODEL).strip()
        if req_prov in ("antigravity_neon", "neon"):
            model_candidates = ["gemini-4-neon", "gemini-4-hydrogen"]
        elif req_prov in ("antigravity_fast", "antigravity_hydrogen"):
            model_candidates = ["gemini-4-hydrogen"]
        else:
            model_candidates = [env_model] + (["gemini-4-neon"] if env_model != "gemini-4-neon" else [])

        prompt_payload = _build_multimodal_prompt(ga_mod, q_text, clean_atts)
        inline_skills = _build_dairy_inline_skills(ga_mod, farm_id, is_main_global)

        _emit({"type": "status", "text": "מפעיל את סוכן Antigravity SDK..."})
        answer_text = ""
        recoverable = False
        model_used: str | None = None
        ag_meta: dict[str, Any] = {}

        try:
            answer_text, model_used, ag_meta = asyncio.run(
                _run_antigravity_turn_async(
                    ga_mod=ga_mod,
                    api_key=api_key,
                    model_candidates=model_candidates,
                    system_instructions=sys_inst,
                    inline_skills=inline_skills,
                    sdk_tools=sdk_tools,
                    save_dir=save_dir,
                    conv_id=temp_conv_id,
                    prompt_payload=prompt_payload,
                    q_text=q_text,
                    history_blob=f"{ctx['recent_history_blob']}\n{ctx['referenced_msgs_blob']}",
                    user_role=user_role,
                    read_tools=v2_read_tools,
                    tools_used=tools_used,
                    successful_writes=successful_writes,
                    observed_tool_chunks=observed_tool_chunks,
                    on_emit=_emit,
                    deadline_sec=float(deadline_sec) if deadline_sec is not None else _AG_TIMEOUT_SEC,
                    allow_web=(allowed_tools is None or "web_search" in allowed_tools),
                )
            )
            if not answer_text:
                return _run_v2_fallback("empty_answer", prebuilt_ctx=ctx)
        except Exception as exc:
            logger.exception("ask_bakai_chat_antigravity failed on farm %s: %s", farm_id, exc)
            return _run_v2_fallback(f"runtime_error:{type(exc).__name__}", prebuilt_ctx=ctx)
        finally:
            if stateless or not eff_session_id:
                try:
                    tmp_db = os.path.join(save_dir, f"{temp_conv_id}.db")
                    if os.path.exists(tmp_db):
                        os.remove(tmp_db)
                except Exception:
                    pass

        ag_suggestions = [] if (channel or "").strip().lower() == "whatsapp" else list(ag_meta.pop("suggestions", None) or [])
        extra_out: dict[str, Any] = {}
        if ag_meta:
            extra_out["antigravity_meta"] = ag_meta
        if ag_suggestions:
            extra_out["suggestions"] = ag_suggestions

        return finalize_v2_assistant_turn(
            farm_id=farm_id,
            question=question,
            q_text=q_text,
            session_id=eff_session_id,
            user_seq=ctx["user_seq"],
            user_created_at=ctx["user_created_at"],
            answer_text=answer_text,
            tools_used=tools_used,
            ui_actions=ui_actions,
            recoverable=recoverable,
            engine_name="antigravity",
            provider_used=req_prov or "antigravity",
            model_used=model_used or model_candidates[0],
            verified=(not recoverable),
            stateless=stateless,
            on_emit=_emit,
            extra_meta=extra_out or None,
            lang=ctx.get("lang"),
        )
    finally:
        sem.release()
