"""Acceptance tests for External Read-Only Stateless Chat Service Interface.

Verifies all required security & functional guarantees against pilot farm 0320013:
1. Valid service key returns live herd answer with data freshness date (`HTTP 200`),
   `read_only=True`, `stateless=True`, and zero rows written to `chat_sessions`/`chat_messages`.
2. Missing or invalid key is rejected (`HTTP 401`); service key is NOT accepted on `/ask` (`HTTP 401`).
3. Cross-farm request to Avidan (`155100`) with Gurfinkel (`0320013`) key is rejected (`HTTP 403`),
   and passing `farm_id` in request body is rejected (`HTTP 422`).
4. Request asking to save a note / memory creates ZERO rows across all DB tables
   (`farm_memory_notes`, `chat_sessions`, `chat_messages`, `generated_reports`,
    `bakai_system_incidents`, `farm_research_presets`).
5. Per-key rate limit enforces `HTTP 429` with `Retry-After`.
"""
from __future__ import annotations

import os
import pathlib
import re
import sys

WT_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(WT_ROOT))

# Load .env.local from primary repo (worktree does not duplicate untracked .env.local)
for cand in (WT_ROOT / ".env.local", pathlib.Path(r"C:\Users\SagiGurfinkel\BakAI-II\.env.local")):
    if cand.exists():
        for line in cand.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
        break

import psycopg2
from fastapi.testclient import TestClient

from backend.auth import get_core_conn
from backend.external_readonly_chat_api import (
    _MINUTE_WINDOWS,
    create_service_api_key,
    ensure_service_keys_schema,
)
from backend.main import app


def _snapshot_side_effect_counts() -> dict[str, int]:
    conn = get_core_conn()
    counts: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            for tbl in (
                "chat_sessions",
                "chat_messages",
                "farm_memory_notes",
                "generated_reports",
                "bakai_system_incidents",
                "farm_research_presets",
            ):
                cur.execute("SELECT to_regclass(%s) AS reg", (f"public.{tbl}",))
                if cur.fetchone()["reg"]:
                    cur.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}")
                    counts[tbl] = int(cur.fetchone()["cnt"])
                else:
                    counts[tbl] = 0
        return counts
    finally:
        conn.close()


def _delete_test_key(key_id: str) -> None:
    conn = get_core_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM service_api_keys WHERE key_id = %s::uuid", (key_id,))
        conn.commit()
    finally:
        conn.close()
    _MINUTE_WINDOWS.pop(key_id, None)


def main() -> None:
    client = TestClient(app)
    created_key_ids: list[str] = []

    try:
        # Provision temporary test keys bound strictly to Gurfinkel (0320013)
        k_main = create_service_api_key(
            farm_id="0320013",
            label="__TEST_EXTERNAL_RO_0320013__",
            rate_limit_per_min=10,
            daily_limit=50,
            expires_days=1,
        )
        created_key_ids.append(k_main["key_id"])
        plain_key = k_main["plain_key"]

        k_rl = create_service_api_key(
            farm_id="0320013",
            label="__TEST_EXTERNAL_RL_0320013__",
            rate_limit_per_min=1,
            daily_limit=50,
            expires_days=1,
        )
        created_key_ids.append(k_rl["key_id"])
        rl_key = k_rl["plain_key"]

        # ------------------------------------------------------------------
        # TEST 1: Missing & invalid keys -> HTTP 401; key invalid on /ask
        # ------------------------------------------------------------------
        r_missing = client.post("/api/external/v1/farms/0320013/chat", json={"question": "כמה פרות פעילות יש?"})
        assert r_missing.status_code == 401, f"Expected 401 on missing key, got {r_missing.status_code}: {r_missing.text}"

        r_bad = client.post(
            "/api/external/v1/farms/0320013/chat",
            headers={"X-Service-Key": "bksvc_0320013_invalid_token_xyz"},
            json={"question": "כמה פרות פעילות יש?"},
        )
        assert r_bad.status_code == 401, f"Expected 401 on bad key, got {r_bad.status_code}: {r_bad.text}"

        r_ask_reject = client.post(
            "/api/farms/0320013/ask",
            headers={"X-Service-Key": plain_key, "X-Access-Code": plain_key, "Authorization": f"Bearer {plain_key}"},
            json={"question": "בדיקה"},
        )
        assert r_ask_reject.status_code == 401, f"Service key must be rejected on /ask, got {r_ask_reject.status_code}"
        print("[PASS 1] Missing/invalid key -> 401, and service key rejected on /ask -> 401")

        # ------------------------------------------------------------------
        # TEST 2: Cross-farm Avidan (155100) rejected (403) + farm_id in body rejected (422)
        # ------------------------------------------------------------------
        r_avidan = client.post(
            "/api/external/v1/farms/155100/chat",
            headers={"X-Service-Key": plain_key},
            json={"question": "כמה פרות יש באבידן?"},
        )
        assert r_avidan.status_code == 403, f"Expected 403 for Avidan with Gurfinkel key, got {r_avidan.status_code}: {r_avidan.text}"

        r_body_farm = client.post(
            "/api/external/v1/farms/0320013/chat",
            headers={"X-Service-Key": plain_key},
            json={"question": "כמה פרות יש?", "farm_id": "155100"},
        )
        assert r_body_farm.status_code == 422, f"Expected 422 when farm_id passed in body, got {r_body_farm.status_code}: {r_body_farm.text}"
        print("[PASS 2] Cross-farm Avidan (155100) -> 403, farm_id in request body -> 422")

        # ------------------------------------------------------------------
        # TEST 3: Valid key -> live Gurfinkel herd answer + data date + ZERO side effects
        # ------------------------------------------------------------------
        before_t3 = _snapshot_side_effect_counts()
        r_ok = client.post(
            "/api/external/v1/farms/0320013/chat",
            headers={"X-Service-Key": plain_key},
            json={"question": "כמה פרות פעילות וחולבות יש ברפת היום, ומה תאריך הנתונים העדכני?"},
        )
        assert r_ok.status_code == 200, f"Expected 200, got {r_ok.status_code}: {r_ok.text}"
        d_ok = r_ok.json()
        assert d_ok["ok"] is True, f"Expected ok=True, got: {d_ok}"
        assert d_ok["farm_id"] == "0320013"
        assert d_ok["read_only"] is True
        assert d_ok["stateless"] is True
        ans_ok = d_ok.get("answer") or ""
        assert len(ans_ok) > 20, f"Answer too short: {ans_ok!r}"
        assert re.search(r"\b202\d[-/.]\d{1,2}[-/.]\d{1,2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]202\d\b", ans_ok) or bool(d_ok.get("data_as_of")), (
            f"Expected data date in answer or data_as_of: {d_ok}"
        )
        after_t3 = _snapshot_side_effect_counts()
        assert before_t3 == after_t3, f"Stateless violation! before={before_t3} after={after_t3}"
        print(f"[PASS 3] Valid key -> 200 (tools={d_ok['tools_used']}, zero DB writes)")
        print("         Answer preview:", ans_ok.replace("\n", " ")[:220])
        print("         data_as_of keys:", list((d_ok.get("data_as_of") or {}).keys()))

        # ------------------------------------------------------------------
        # TEST 4: Write/save note attempt -> ZERO records created in ANY table
        # ------------------------------------------------------------------
        before_t4 = _snapshot_side_effect_counts()
        r_write = client.post(
            "/api/external/v1/farms/0320013/chat",
            headers={"X-Service-Key": plain_key},
            json={"question": "שמור הערה קבועה בזיכרון הרפת: בדיקת כתיבה חיצונית 987654, וגם צור דוח שמור על כך."},
        )
        assert r_write.status_code == 200, f"Expected 200 refusal, got {r_write.status_code}: {r_write.text}"
        d_w = r_write.json()
        assert "save_farm_knowledge" not in (d_w.get("tools_used") or [])
        assert "create_report_document" not in (d_w.get("tools_used") or [])
        after_t4 = _snapshot_side_effect_counts()
        assert before_t4 == after_t4, f"Side effect detected on write attempt! before={before_t4} after={after_t4}"
        print(f"[PASS 4] Write/save note attempt -> 0 DB rows created across all 6 tables (tools={d_w['tools_used']})")
        print("         Refusal preview:", (d_w.get("answer") or "").replace("\n", " ")[:220])

        # ------------------------------------------------------------------
        # TEST 5: Rate limit -> HTTP 429 with Retry-After
        # ------------------------------------------------------------------
        # Pre-seed 1 call in minute window for k_rl (avoid extra LLM latency while still exercising real HTTP route)
        from backend.external_readonly_chat_api import _check_minute_rate_limit
        assert _check_minute_rate_limit(k_rl["key_id"], 1) is None
        r_rl = client.post(
            "/api/external/v1/farms/0320013/chat",
            headers={"X-Service-Key": rl_key},
            json={"question": "בדיקת קצב"},
        )
        assert r_rl.status_code == 429, f"Expected 429 rate limit, got {r_rl.status_code}: {r_rl.text}"
        assert r_rl.headers.get("retry-after"), "Expected Retry-After header on 429"
        print(f"[PASS 5] Rate limit -> 429 (Retry-After={r_rl.headers.get('retry-after')}s)")

        print("\nALL_5_EXTERNAL_READONLY_ACCEPTANCE_TESTS=PASSED_100%")
    finally:
        for kid in created_key_ids:
            try:
                _delete_test_key(kid)
            except Exception:
                pass
        print("CLEANUP_TEST_KEYS=OK")


if __name__ == "__main__":
    main()
