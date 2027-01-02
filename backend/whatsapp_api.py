"""Official Meta WhatsApp Cloud API integration for BakAI-II (multi-farm, multi-number, voice & images)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlunparse

import httpx
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel

from backend.ai_agent import PUBLIC_BASE_URL, ask_bakai_chat, create_chat_session
from backend.auth import (
    ensure_auth_schema,
    get_core_conn,
    get_current_user,
)

logger = logging.getLogger("bakai.whatsapp")

META_GRAPH_VERSION = os.getenv("META_WHATSAPP_GRAPH_VERSION", "v21.0").strip() or "v21.0"
DEFAULT_VERIFY_TOKEN = (os.getenv("META_WHATSAPP_VERIFY_TOKEN") or "bakai2-wa-verify-2026").strip()

router = APIRouter(tags=["whatsapp"])

_WA_SCHEMA_LOCK = threading.Lock()
_WA_SCHEMA_READY = False
_UNAUTH_COOLDOWN: dict[str, float] = {}


def normalize_wa_phone(raw: str | None) -> str:
    """Normalize phone strings ('+972-50-1234567', '0501234567') to clean E.164 digits without '+'."""
    digits = re.sub(r"\D+", "", str(raw or "").strip())
    if not digits:
        return ""
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("0") and len(digits) in (9, 10):
        digits = "972" + digits[1:]
    return digits[:24]


def _normalize_farm_id(raw: str | None) -> str:
    fid = str(raw or "").strip()
    if fid == "320013":
        return "0320013"
    if fid.upper() == "MAIN":
        return "MAIN"
    if fid.upper() == "SHARED":
        return "SHARED"
    return fid


def ensure_whatsapp_schema(conn=None) -> None:
    """Idempotently create central WhatsApp channels, contacts, and dedup tables."""
    global _WA_SCHEMA_READY
    if _WA_SCHEMA_READY:
        return
    with _WA_SCHEMA_LOCK:
        if _WA_SCHEMA_READY:
            return
        own = conn is None
        if own:
            conn = get_core_conn()
        try:
            ensure_auth_schema(conn)
            with conn.cursor() as cur:
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS whatsapp_farm_channels (
                        phone_number_id VARCHAR(64) PRIMARY KEY,
                        farm_id VARCHAR(20) NOT NULL,
                        display_phone TEXT NOT NULL DEFAULT '',
                        label TEXT NOT NULL DEFAULT '',
                        access_token TEXT,
                        verify_token TEXT,
                        is_test_number BOOLEAN NOT NULL DEFAULT FALSE,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                    );

                    CREATE TABLE IF NOT EXISTS whatsapp_contacts (
                        wa_phone VARCHAR(32) PRIMARY KEY,
                        contact_name TEXT NOT NULL DEFAULT '',
                        farm_id VARCHAR(20) NOT NULL,
                        role VARCHAR(32) NOT NULL DEFAULT 'farm_worker'
                            CHECK (role IN ('super_admin', 'farm_admin', 'farm_worker', 'farm_viewer_ai')),
                        active_farm_id VARCHAR(20),
                        lang VARCHAR(8) NOT NULL DEFAULT 'he',
                        session_map JSONB NOT NULL DEFAULT '{}'::jsonb,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        last_seen_at TIMESTAMP WITH TIME ZONE,
                        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                    );

                    CREATE INDEX IF NOT EXISTS idx_wa_contacts_farm
                        ON whatsapp_contacts (farm_id, is_active);

                    CREATE TABLE IF NOT EXISTS whatsapp_processed_messages (
                        wa_msg_id VARCHAR(128) PRIMARY KEY,
                        created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT NOW()
                    );
                    """
                )
            conn.commit()
            _WA_SCHEMA_READY = True
        finally:
            if own:
                conn.close()


def _require_wa_admin(request: Request, target_farm_id: str | None = None) -> dict[str, Any]:
    user = get_current_user(request)
    role = user.get("role")
    if role not in ("super_admin", "farm_admin"):
        raise HTTPException(status_code=403, detail="נדרשת הרשאת מנהל")
    if role != "super_admin" and target_farm_id:
        nf = _normalize_farm_id(target_farm_id)
        if nf == "SHARED" or nf == "MAIN" or nf != str(user.get("farm_id") or ""):
            raise HTTPException(status_code=403, detail="אין הרשאה לנהל רפת זו")
    return user


def _mask_token(tok: str | None) -> str:
    t = str(tok or "").strip()
    if not t:
        return ""
    if len(t) <= 10:
        return "***"
    return f"{t[:5]}…{t[-4:]}"


def _resolve_channel_token(ch: dict[str, Any] | None) -> str:
    tok = str((ch or {}).get("access_token") or "").strip()
    if tok:
        return tok
    return (os.getenv("META_WHATSAPP_TOKEN") or "").strip()


def _verify_meta_signature(raw_body: bytes, sig_hdr: str | None) -> bool:
    secret = (os.getenv("META_WHATSAPP_APP_SECRET") or "").strip()
    if not secret:
        return True
    if not sig_hdr or not sig_hdr.startswith("sha256="):
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, sig_hdr.split("=", 1)[1].strip())


def format_reply_for_whatsapp(text: str) -> str:
    """Convert BakAI markdown & relative links into clean clickable WhatsApp formatting."""
    s = str(text or "").strip()
    if not s:
        return "לא התקבלה תשובה."
    # Expand relative /app/... and /api/... links to full BakAI-II URLs
    s = re.sub(r"\[([^\]]+)\]\((/(?:app|api)/[^)\s]+)\)", rf"\1:\n{PUBLIC_BASE_URL}\2", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1:\n\2", s)
    s = re.sub(r"(^|[\s(])(/(?:app|api)/[^\s)<]+)", rf"\1{PUBLIC_BASE_URL}\2", s)
    # Convert Markdown headings and **bold** -> WhatsApp *bold*
    s = re.sub(r"^#{1,6}\s*(.+)$", r"*\1*", s, flags=re.MULTILINE)
    s = re.sub(r"\*\*([^\n*]+?)\*\*", r"*\1*", s)
    # Remove any accidental backticks around URLs
    s = re.sub(r"`(https?://[^`]+)`", r"\1", s)
    return s.strip()


def split_whatsapp_chunks(text: str, max_len: int = 3800) -> list[str]:
    """Split long replies safely below Meta's 4096-char limit without breaking lines mid-URL."""
    txt = str(text or "").strip()
    if len(txt) <= max_len:
        return [txt] if txt else []
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for para in txt.split("\n"):
        add = len(para) + 1
        if cur and cur_len + add > max_len:
            chunks.append("\n".join(cur))
            cur = [para]
            cur_len = len(para)
        elif add > max_len:
            if cur:
                chunks.append("\n".join(cur))
                cur, cur_len = [], 0
            for i in range(0, len(para), max_len):
                chunks.append(para[i:i + max_len])
        else:
            cur.append(para)
            cur_len += add
    if cur:
        chunks.append("\n".join(cur))
    return chunks


def _graph_url(path: str) -> str:
    clean = path.lstrip("/")
    return urlunparse(("https", "graph.facebook.com", f"/{META_GRAPH_VERSION}/{clean}", "", "", ""))


def send_whatsapp_text(phone_number_id: str, access_token: str, to_phone: str, text: str) -> dict[str, Any]:
    if not phone_number_id or not access_token or not to_phone:
        return {"ok": False, "error": "Missing WhatsApp credentials or recipient"}
    url = _graph_url(f"{phone_number_id}/messages")
    headers = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"}
    last_res: dict[str, Any] = {"ok": False}
    for part in split_whatsapp_chunks(format_reply_for_whatsapp(text)):
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_phone,
            "type": "text",
            "text": {"preview_url": False, "body": part},
        }
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=18.0)
            if 200 <= r.status_code < 300:
                last_res = {"ok": True, "data": r.json()}
            else:
                logger.warning("Meta WhatsApp send failed HTTP %s: %s", r.status_code, r.text[:300])
                last_res = {"ok": False, "status": r.status_code, "error": r.text[:300]}
        except Exception as exc:
            logger.warning("Meta WhatsApp send exception: %s", exc)
            last_res = {"ok": False, "error": str(exc)}
    return last_res


def _mark_wa_read(phone_number_id: str, access_token: str, wa_msg_id: str) -> None:
    if not phone_number_id or not access_token or not wa_msg_id:
        return
    try:
        httpx.post(
            _graph_url(f"{phone_number_id}/messages"),
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            json={"messaging_product": "whatsapp", "status": "read", "message_id": wa_msg_id},
            timeout=6.0,
        )
    except Exception:
        pass


def _download_meta_media(media_id: str, access_token: str) -> tuple[bytes, str] | tuple[None, None]:
    if not media_id or not access_token:
        return None, None
    headers = {"Authorization": f"Bearer {access_token}"}
    try:
        meta_r = httpx.get(_graph_url(media_id), headers=headers, timeout=12.0)
        if meta_r.status_code != 200:
            return None, None
        info = meta_r.json()
        dl_url = info.get("url")
        mime = str(info.get("mime_type") or "").split(";")[0].strip().lower()
        if not dl_url:
            return None, None
        bin_r = httpx.get(dl_url, headers=headers, timeout=22.0)
        if bin_r.status_code != 200 or not bin_r.content or len(bin_r.content) > 6_000_000:
            return None, None
        return bin_r.content, (mime or str(bin_r.headers.get("content-type") or "").split(";")[0].strip().lower())
    except Exception as exc:
        logger.warning("Failed downloading Meta media %s: %s", media_id, exc)
        return None, None


def _transcribe_audio_bytes(raw_bytes: bytes, mime_type: str, lang: str = "he") -> str:
    """Transcribe WhatsApp voice notes using Gemini."""
    from backend.vet_api import GEMINI_VET_MODELS, _SILENT_TRANSCRIPT_MARKERS, _clean_audio_mime

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key or not raw_bytes:
        return ""
    b64 = base64.b64encode(raw_bytes).decode("ascii")
    lang_hint = {"he": "עברית (Hebrew)", "en": "English", "th": "Thai"}.get((lang or "he").lower(), "עברית (Hebrew)")
    prompt = (
        f"תמלל במדויק רק דיבור אנושי ברור בהקלטת הווטסאפ בשפה {lang_hint}. "
        "אל תנחש מילים שלא נשמעו. אם שקט — החזר [SILENT]. החזר רק את הטקסט הנקי."
    )
    payload = {
        "contents": [{"role": "user", "parts": [
            {"inlineData": {"mimeType": _clean_audio_mime(mime_type or "audio/ogg"), "data": b64}},
            {"text": prompt},
        ]}],
        "generationConfig": {"temperature": 0.0},
    }
    headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
    for mpath in GEMINI_VET_MODELS:
        url = urlunparse(("https", "generativelanguage.googleapis.com", f"/v1beta/{mpath}:generateContent", "", "", ""))
        try:
            r = httpx.post(url, headers=headers, json=payload, timeout=22.0)
            if r.status_code == 200:
                cands = r.json().get("candidates") or []
                parts_out = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
                txt = "".join(str(p.get("text") or "") for p in parts_out if isinstance(p, dict) and p.get("text") and not p.get("thought")).strip()
                low = txt.lower()
                if not txt or low in _SILENT_TRANSCRIPT_MARKERS or "[silent]" in low:
                    return ""
                return txt
        except Exception:
            continue
    return ""


def _claim_processed_message(wa_msg_id: str) -> bool:
    """Return True if this wa_msg_id has NOT been processed yet (idempotent lock)."""
    if not wa_msg_id:
        return True
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO whatsapp_processed_messages (wa_msg_id) VALUES (%s) ON CONFLICT (wa_msg_id) DO NOTHING RETURNING wa_msg_id",
                (wa_msg_id[:128],),
            )
            row = cur.fetchone()
            cur.execute("DELETE FROM whatsapp_processed_messages WHERE created_at < NOW() - INTERVAL '7 days'")
        conn.commit()
        return bool(row)
    finally:
        conn.close()


def _lookup_channel_and_contact(phone_number_id: str, wa_phone: str) -> tuple[dict | None, dict | None]:
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT phone_number_id, farm_id, display_phone, label, access_token, verify_token, is_test_number, is_active FROM whatsapp_farm_channels WHERE phone_number_id = %s",
                (phone_number_id,),
            )
            ch = cur.fetchone()
            cur.execute(
                "SELECT wa_phone, contact_name, farm_id, role, active_farm_id, lang, session_map, is_active FROM whatsapp_contacts WHERE wa_phone = %s",
                (wa_phone,),
            )
            ct = cur.fetchone()
        return (dict(ch) if ch else None), (dict(ct) if ct else None)
    finally:
        conn.close()


def process_incoming_wa_message(phone_number_id: str, msg: dict[str, Any]) -> None:
    """Process one normalized Meta WhatsApp message asynchronously and reply via Cloud API."""
    wa_msg_id = str(msg.get("id") or "").strip()
    sender_phone = normalize_wa_phone(msg.get("from"))
    if not sender_phone or not _claim_processed_message(wa_msg_id):
        return

    channel, contact = _lookup_channel_and_contact(phone_number_id, sender_phone)
    # Optional env fallback if no channel row exists yet for initial sandbox tests
    if not channel:
        env_pid = (os.getenv("META_WHATSAPP_PHONE_ID") or "").strip()
        if env_pid and env_pid == phone_number_id:
            channel = {
                "phone_number_id": phone_number_id,
                "farm_id": "SHARED",
                "access_token": (os.getenv("META_WHATSAPP_TOKEN") or "").strip(),
                "is_active": True,
            }
    if not channel or not channel.get("is_active"):
        logger.info("Ignoring message for unregistered/inactive WhatsApp channel %s", phone_number_id)
        return

    access_token = _resolve_channel_token(channel)
    if not access_token:
        logger.warning("Missing Meta access token for channel %s", phone_number_id)
        return

    # Strict whitelist gate (prevent unauthorized access to farm data)
    if not contact or not contact.get("is_active"):
        now_m = time.monotonic()
        if now_m - _UNAUTH_COOLDOWN.get(sender_phone, 0.0) > 1800.0:
            _UNAUTH_COOLDOWN[sender_phone] = now_m
            send_whatsapp_text(
                phone_number_id,
                access_token,
                sender_phone,
                "מספר הטלפון אינו מורשה במערכת BakAI-II. פנה למנהל הרפת לחיבור המספר.",
            )
        return

    ch_farm = _normalize_farm_id(channel.get("farm_id"))
    ct_farm = _normalize_farm_id(contact.get("farm_id"))
    ct_role = str(contact.get("role") or "farm_worker")
    if ch_farm != "SHARED" and ct_role != "super_admin" and ct_farm != ch_farm:
        send_whatsapp_text(
            phone_number_id,
            access_token,
            sender_phone,
            "אין לך הרשאה לגשת למספר ווטסאפ של רפת זו.",
        )
        return

    _mark_wa_read(phone_number_id, access_token, wa_msg_id)

    # Determine target farm context
    if ch_farm != "SHARED":
        target_farm = ch_farm
    else:
        target_farm = _normalize_farm_id(contact.get("active_farm_id") or ct_farm or "0320013")

    mtype = str(msg.get("type") or "").lower()
    q_text = ""
    attachments: list[dict[str, str]] = []

    if mtype == "text":
        q_text = str(((msg.get("text") or {}).get("body")) or "").strip()
    elif mtype == "button":
        q_text = str(((msg.get("button") or {}).get("text")) or "").strip()
    elif mtype == "interactive":
        inter = msg.get("interactive") or {}
        q_text = str(
            ((inter.get("button_reply") or {}).get("title"))
            or ((inter.get("list_reply") or {}).get("title"))
            or ""
        ).strip()
    elif mtype == "image":
        img_obj = msg.get("image") or {}
        q_text = str(img_obj.get("caption") or "").strip()
        raw_bytes, mime = _download_meta_media(str(img_obj.get("id") or ""), access_token)
        if raw_bytes:
            attachments.append({
                "mime_type": mime if (mime and mime.startswith("image/")) else "image/jpeg",
                "data_base64": base64.b64encode(raw_bytes).decode("ascii"),
                "name": "תמונת ווטסאפ",
            })
    elif mtype in ("audio", "voice"):
        aud_obj = msg.get(mtype) or msg.get("audio") or {}
        raw_bytes, mime = _download_meta_media(str(aud_obj.get("id") or ""), access_token)
        if raw_bytes:
            q_text = _transcribe_audio_bytes(raw_bytes, mime or "audio/ogg", contact.get("lang") or "he")
        if not q_text:
            send_whatsapp_text(phone_number_id, access_token, sender_phone, "לא הצלחתי לשמוע דיבור ברור בהקלטה. נסה להקליט שוב או לכתוב בקצרה.")
            return
    else:
        send_whatsapp_text(phone_number_id, access_token, sender_phone, "ניתן לשלוח אלי הודעות טקסט, הקלטות קוליות או תמונות.")
        return

    low_cmd = q_text.strip().lower()
    # Handle quick context / session control commands
    if low_cmd in ("#עזרה", "/help", "עזרה"):
        help_lines = [
            f"*BakAI-II — ווטסאפ רפת ({target_farm})*",
            "• שאל כל שאלה בטקסט, הקלטה קולית או תמונה.",
            "• `#חדש` — פתיחת שיחה חדשה נקייה.",
        ]
        if ct_role == "super_admin":
            help_lines.append("• מעבר הקשר: `#גורפינקל`, `#אבידן`, `#ראשי`.")
        send_whatsapp_text(phone_number_id, access_token, sender_phone, "\n".join(help_lines))
        return

    if low_cmd in ("#חדש", "שיחה חדשה", "/new"):
        sess_map = dict(contact.get("session_map") or {})
        sess_map.pop(target_farm, None)
        conn = get_core_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE whatsapp_contacts SET session_map = %s::jsonb, updated_at = NOW() WHERE wa_phone = %s",
                    (json.dumps(sess_map), sender_phone),
                )
            conn.commit()
        finally:
            conn.close()
        send_whatsapp_text(phone_number_id, access_token, sender_phone, f"✓ נפתחה שיחה חדשה עבור משק {target_farm}. מה תרצה לבדוק?")
        return

    if ct_role == "super_admin" and ch_farm == "SHARED" and low_cmd in ("#גורפינקל", "#0320013", "#אבידן", "#155100", "#ראשי", "#main"):
        next_farm = "0320013" if ("גורפינקל" in low_cmd or "0320013" in low_cmd) else ("155100" if ("אבידן" in low_cmd or "155100" in low_cmd) else "MAIN")
        conn = get_core_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE whatsapp_contacts SET active_farm_id = %s, updated_at = NOW() WHERE wa_phone = %s",
                    (next_farm, sender_phone),
                )
            conn.commit()
        finally:
            conn.close()
        send_whatsapp_text(phone_number_id, access_token, sender_phone, f"✓ הקשר השיחה הועבר אל *{next_farm}*.")
        return

    sess_map = dict(contact.get("session_map") or {})
    existing_sid = sess_map.get(target_farm)
    if not existing_sid:
        try:
            created = create_chat_session(
                farm_id=target_farm,
                title=f"WhatsApp · {contact.get('contact_name') or sender_phone}",
                owner_key=f"wa:{sender_phone}",
                owner_label=f"WhatsApp · {contact.get('contact_name') or sender_phone}",
            )
            existing_sid = created.get("session_id")
        except Exception:
            existing_sid = None

    try:
        res = ask_bakai_chat(
            question=q_text,
            farm_id=target_farm,
            session_id=existing_sid,
            channel="whatsapp",
            attachments=attachments,
            user_role=ct_role,
            owner_key=f"wa:{sender_phone}",
        )
        reply_text = str(res.get("answer") or "").strip() or "לא התקבלה תשובה."
        used_sid = str(res.get("session_id") or existing_sid or "")
        if used_sid and used_sid != sess_map.get(target_farm):
            sess_map[target_farm] = used_sid
        conn = get_core_conn()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE whatsapp_contacts SET session_map = %s::jsonb, last_seen_at = NOW(), updated_at = NOW() WHERE wa_phone = %s",
                    (json.dumps(sess_map), sender_phone),
                )
            conn.commit()
        finally:
            conn.close()
        send_whatsapp_text(phone_number_id, access_token, sender_phone, reply_text)
    except Exception as exc:
        logger.exception("WhatsApp chat execution failed (%s / %s): %s", target_farm, sender_phone, exc)
        send_whatsapp_text(phone_number_id, access_token, sender_phone, "מצטער, אירעה שגיאה זמנית בעיבוד הפנייה. נא לנסות שוב בעוד רגע.")


# ---------------------------------------------------------------------------
# Meta Webhook Endpoints
# ---------------------------------------------------------------------------

@router.get("/api/whatsapp/webhook")
def whatsapp_webhook_verify(request: Request):
    mode = (request.query_params.get("hub.mode") or "").strip()
    token = (request.query_params.get("hub.verify_token") or "").strip()
    challenge = request.query_params.get("hub.challenge") or ""
    if mode != "subscribe" or not token:
        raise HTTPException(status_code=403, detail="Invalid verification request")

    matched = hmac.compare_digest(token, DEFAULT_VERIFY_TOKEN)
    if not matched:
        conn = get_core_conn()
        try:
            ensure_whatsapp_schema(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT verify_token FROM whatsapp_farm_channels WHERE is_active = TRUE AND verify_token IS NOT NULL")
                for row in cur.fetchall():
                    vt = str(row.get("verify_token") or "").strip()
                    if vt and hmac.compare_digest(token, vt):
                        matched = True
                        break
        finally:
            conn.close()
    if not matched:
        raise HTTPException(status_code=403, detail="Verify token mismatch")
    return Response(content=str(challenge), media_type="text/plain")


@router.post("/api/whatsapp/webhook")
async def whatsapp_webhook_receive(request: Request, background_tasks: BackgroundTasks):
    raw_body = await request.body()
    if not _verify_meta_signature(raw_body, request.headers.get("x-hub-signature-256")):
        raise HTTPException(status_code=403, detail="Invalid webhook signature")
    try:
        payload = json.loads(raw_body.decode("utf-8") or "{}")
    except Exception:
        return {"status": "ignored"}

    if payload.get("object") != "whatsapp_business_account":
        return {"status": "ok"}

    for entry in (payload.get("entry") or []):
        for change in (entry.get("changes") or []):
            val = change.get("value") or {}
            pid = str(((val.get("metadata") or {}).get("phone_number_id")) or "").strip()
            if not pid:
                continue
            for msg in (val.get("messages") or []):
                if isinstance(msg, dict) and msg.get("from"):
                    background_tasks.add_task(process_incoming_wa_message, pid, msg)
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Admin Management API (Channels & Contacts)
# ---------------------------------------------------------------------------

class WaChannelBody(BaseModel):
    phone_number_id: str
    farm_id: str
    display_phone: str = ""
    label: str = ""
    access_token: str | None = None
    verify_token: str | None = None
    is_test_number: bool = False
    is_active: bool = True


class WaContactBody(BaseModel):
    wa_phone: str
    contact_name: str
    farm_id: str
    role: str = "farm_worker"
    lang: str = "he"
    is_active: bool = True


@router.get("/api/whatsapp/config")
def get_whatsapp_admin_config(request: Request, farm_id: str | None = None):
    user = _require_wa_admin(request)
    is_super = user.get("role") == "super_admin"
    scoped_farm = _normalize_farm_id(farm_id) if (is_super and farm_id) else (None if is_super else _normalize_farm_id(user.get("farm_id")))

    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            if scoped_farm:
                cur.execute(
                    "SELECT phone_number_id, farm_id, display_phone, label, access_token, verify_token, is_test_number, is_active, created_at FROM whatsapp_farm_channels WHERE farm_id = %s ORDER BY created_at DESC",
                    (scoped_farm,),
                )
            else:
                cur.execute(
                    "SELECT phone_number_id, farm_id, display_phone, label, access_token, verify_token, is_test_number, is_active, created_at FROM whatsapp_farm_channels ORDER BY farm_id, created_at DESC"
                )
            channels = []
            for r in cur.fetchall():
                d = dict(r)
                d["has_token"] = bool((d.get("access_token") or "").strip() or os.getenv("META_WHATSAPP_TOKEN"))
                d["token_preview"] = _mask_token(d.get("access_token")) or ("(ממשתנה סביבה)" if os.getenv("META_WHATSAPP_TOKEN") else "")
                d.pop("access_token", None)
                d["verify_token"] = d.get("verify_token") or DEFAULT_VERIFY_TOKEN
                d["created_at"] = str(d["created_at"]) if d.get("created_at") else None
                channels.append(d)

            if scoped_farm:
                cur.execute(
                    "SELECT wa_phone, contact_name, farm_id, role, active_farm_id, lang, is_active, last_seen_at, created_at FROM whatsapp_contacts WHERE farm_id = %s ORDER BY created_at DESC",
                    (scoped_farm,),
                )
            else:
                cur.execute(
                    "SELECT wa_phone, contact_name, farm_id, role, active_farm_id, lang, is_active, last_seen_at, created_at FROM whatsapp_contacts ORDER BY farm_id, created_at DESC"
                )
            contacts = []
            for r in cur.fetchall():
                d = dict(r)
                d["last_seen_at"] = str(d["last_seen_at"]) if d.get("last_seen_at") else None
                d["created_at"] = str(d["created_at"]) if d.get("created_at") else None
                contacts.append(d)
    finally:
        conn.close()

    return {
        "webhook_url": f"{PUBLIC_BASE_URL}/api/whatsapp/webhook",
        "default_verify_token": DEFAULT_VERIFY_TOKEN,
        "has_global_token": bool((os.getenv("META_WHATSAPP_TOKEN") or "").strip()),
        "has_app_secret": bool((os.getenv("META_WHATSAPP_APP_SECRET") or "").strip()),
        "channels": channels,
        "contacts": contacts,
    }


@router.post("/api/whatsapp/channels")
def upsert_whatsapp_channel(body: WaChannelBody, request: Request):
    nf = _normalize_farm_id(body.farm_id)
    _require_wa_admin(request, nf)
    pid = re.sub(r"[^\dA-Za-z_-]", "", (body.phone_number_id or "").strip())
    if not pid:
        raise HTTPException(status_code=400, detail="נדרש Phone Number ID מלוח Meta")
    tok = (body.access_token or "").strip() or None
    vtok = (body.verify_token or "").strip() or DEFAULT_VERIFY_TOKEN
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_farm_channels (phone_number_id, farm_id, display_phone, label, access_token, verify_token, is_test_number, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (phone_number_id) DO UPDATE SET
                    farm_id = EXCLUDED.farm_id,
                    display_phone = EXCLUDED.display_phone,
                    label = EXCLUDED.label,
                    access_token = COALESCE(EXCLUDED.access_token, whatsapp_farm_channels.access_token),
                    verify_token = EXCLUDED.verify_token,
                    is_test_number = EXCLUDED.is_test_number,
                    is_active = EXCLUDED.is_active,
                    updated_at = NOW()
                RETURNING phone_number_id, farm_id
                """,
                (pid, nf, (body.display_phone or "").strip(), (body.label or "").strip(), tok, vtok, bool(body.is_test_number), bool(body.is_active)),
            )
            row = cur.fetchone()
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "phone_number_id": row["phone_number_id"], "farm_id": row["farm_id"]}


@router.delete("/api/whatsapp/channels/{phone_number_id}")
def delete_whatsapp_channel(phone_number_id: str, request: Request):
    user = _require_wa_admin(request)
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT farm_id FROM whatsapp_farm_channels WHERE phone_number_id = %s", (phone_number_id,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="ערוץ לא נמצא")
            if user.get("role") != "super_admin" and existing["farm_id"] != user.get("farm_id"):
                raise HTTPException(status_code=403, detail="אין הרשאה למחוק מספר של רפת אחרת")
            cur.execute("DELETE FROM whatsapp_farm_channels WHERE phone_number_id = %s", (phone_number_id,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


@router.post("/api/whatsapp/channels/{phone_number_id}/test")
def test_whatsapp_channel_connection(phone_number_id: str, request: Request):
    user = _require_wa_admin(request)
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM whatsapp_farm_channels WHERE phone_number_id = %s", (phone_number_id,))
            ch = cur.fetchone()
    finally:
        conn.close()
    if not ch:
        raise HTTPException(status_code=404, detail="ערוץ לא נמצא")
    if user.get("role") != "super_admin" and ch["farm_id"] != user.get("farm_id"):
        raise HTTPException(status_code=403, detail="אין הרשאה")
    tok = _resolve_channel_token(dict(ch))
    if not tok:
        raise HTTPException(status_code=400, detail="חסר Access Token לערוץ זה (הזן Token מ־Meta)")
    try:
        r = httpx.get(
            _graph_url(f"{phone_number_id}?fields=id,display_phone_number,verified_name,quality_rating,code_verification_status"),
            headers={"Authorization": f"Bearer {tok}"},
            timeout=12.0,
        )
        data = r.json()
        if 200 <= r.status_code < 300:
            return {"ok": True, "meta": data}
        return {"ok": False, "status": r.status_code, "error": (data.get("error") or {}).get("message") or r.text[:200]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/api/whatsapp/contacts")
def upsert_whatsapp_contact(body: WaContactBody, request: Request):
    nf = _normalize_farm_id(body.farm_id)
    user = _require_wa_admin(request, nf)
    role = (body.role or "farm_worker").strip()
    if role not in ("super_admin", "farm_admin", "farm_worker", "farm_viewer_ai"):
        raise HTTPException(status_code=400, detail="תפקיד לא חוקי")
    if role == "super_admin" and user.get("role") != "super_admin":
        raise HTTPException(status_code=403, detail="רק מנהל-על יכול לשייך איש קשר כמנהל-על")
    phone = normalize_wa_phone(body.wa_phone)
    if len(phone) < 9:
        raise HTTPException(status_code=400, detail="מספר טלפון לא תקין (יש להזין 050... או 97250...)")
    lang = body.lang if body.lang in ("he", "en", "th") else "he"
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO whatsapp_contacts (wa_phone, contact_name, farm_id, role, active_farm_id, lang, is_active)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (wa_phone) DO UPDATE SET
                    contact_name = EXCLUDED.contact_name,
                    farm_id = EXCLUDED.farm_id,
                    role = EXCLUDED.role,
                    lang = EXCLUDED.lang,
                    is_active = EXCLUDED.is_active,
                    updated_at = NOW()
                RETURNING wa_phone, contact_name, farm_id, role
                """,
                (phone, (body.contact_name or "").strip()[:100], nf, role, ("0320013" if nf == "MAIN" else nf), lang, bool(body.is_active)),
            )
            row = cur.fetchone()
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, **dict(row)}


@router.delete("/api/whatsapp/contacts/{wa_phone}")
def delete_whatsapp_contact(wa_phone: str, request: Request):
    user = _require_wa_admin(request)
    phone = normalize_wa_phone(wa_phone)
    conn = get_core_conn()
    try:
        ensure_whatsapp_schema(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT farm_id FROM whatsapp_contacts WHERE wa_phone = %s", (phone,))
            existing = cur.fetchone()
            if not existing:
                raise HTTPException(status_code=404, detail="איש קשר לא נמצא")
            if user.get("role") != "super_admin" and existing["farm_id"] != user.get("farm_id"):
                raise HTTPException(status_code=403, detail="אין הרשאה למחוק מספר של רפת אחרת")
            cur.execute("DELETE FROM whatsapp_contacts WHERE wa_phone = %s", (phone,))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}
