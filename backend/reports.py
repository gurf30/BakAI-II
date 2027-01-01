from __future__ import annotations

import csv
import html
import io
import json
import re
import secrets
import zipfile
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from backend.auth import get_core_conn
from backend.version_info import BAKAI_VERSION_DISPLAY

_REPORTS_SCHEMA_READY = False


def ensure_reports_schema(conn=None) -> None:
    global _REPORTS_SCHEMA_READY
    if _REPORTS_SCHEMA_READY:
        return
    own = conn is None
    if own:
        conn = get_core_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS generated_reports (
                    report_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
                    farm_id VARCHAR(20) NOT NULL,
                    title TEXT NOT NULL,
                    subtitle TEXT,
                    summary TEXT,
                    sections JSONB NOT NULL DEFAULT '[]'::jsonb,
                    share_token VARCHAR(64),
                    report_kind VARCHAR(32) NOT NULL DEFAULT 'research',
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
                ALTER TABLE generated_reports ADD COLUMN IF NOT EXISTS share_token VARCHAR(64);
                ALTER TABLE generated_reports ADD COLUMN IF NOT EXISTS report_kind VARCHAR(32) NOT NULL DEFAULT 'research';
                CREATE INDEX IF NOT EXISTS idx_generated_reports_farm_created
                    ON generated_reports (farm_id, created_at DESC);
            """)
        conn.commit()
        _REPORTS_SCHEMA_READY = True
    finally:
        if own:
            conn.close()


def save_report(
    farm_id: str,
    title: str,
    subtitle: str = "",
    summary: str = "",
    sections: list[dict[str, Any]] | None = None,
    report_kind: str = "research",
) -> dict[str, Any]:
    conn = get_core_conn()
    try:
        ensure_reports_schema(conn)
        clean_sections = sections or []
        token = secrets.token_urlsafe(24)
        kind = (report_kind or "research").strip()[:32]
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO generated_reports (farm_id, title, subtitle, summary, sections, share_token, report_kind)
                VALUES (%s, %s, %s, %s, %s::jsonb, %s, %s)
                RETURNING report_id::text AS report_id, farm_id, title, subtitle, summary, sections, share_token, report_kind, created_at
                """,
                (farm_id, (title or "דוח בקאי").strip(), (subtitle or "").strip(), (summary or "").strip(), json.dumps(clean_sections, ensure_ascii=False), token, kind),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return row
    finally:
        conn.close()


def update_report(
    farm_id: str,
    report_id: str,
    title: str | None = None,
    subtitle: str | None = None,
    summary: str | None = None,
    sections: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Update an existing generated report strictly scoped to farm_id."""
    conn = get_core_conn()
    try:
        ensure_reports_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT report_id::text AS report_id, title, subtitle, summary, sections
                FROM generated_reports
                WHERE report_id = %s::uuid AND farm_id = %s
                """,
                (report_id, farm_id),
            )
            cur_row = cur.fetchone()
            if not cur_row:
                return None
            new_title = (title if title is not None else cur_row["title"] or "דוח בקאי").strip()
            new_sub = (subtitle if subtitle is not None else cur_row["subtitle"] or "").strip()
            new_sum = (summary if summary is not None else cur_row["summary"] or "").strip()
            new_sec = sections if sections is not None else (cur_row["sections"] or [])
            cur.execute(
                """
                UPDATE generated_reports
                SET title = %s, subtitle = %s, summary = %s, sections = %s::jsonb
                WHERE report_id = %s::uuid AND farm_id = %s
                RETURNING report_id::text AS report_id, farm_id, title, subtitle, summary, sections, share_token, report_kind, created_at
                """,
                (new_title, new_sub, new_sum, json.dumps(new_sec, ensure_ascii=False), report_id, farm_id),
            )
            row = dict(cur.fetchone())
        conn.commit()
        return row
    finally:
        conn.close()


def get_report(farm_id: str, report_id: str) -> dict[str, Any] | None:
    conn = get_core_conn()
    try:
        ensure_reports_schema(conn)
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT r.report_id::text AS report_id, r.farm_id, r.title, r.subtitle, r.summary,
                       r.sections, r.share_token, COALESCE(r.report_kind, 'research') AS report_kind,
                       r.created_at, COALESCE(f.farm_name, 'משק ' || r.farm_id) AS farm_name
                FROM generated_reports r
                LEFT JOIN farms f ON f.farm_id = r.farm_id
                WHERE r.report_id = %s::uuid AND r.farm_id = %s
                """,
                (report_id, farm_id),
            )
            row = cur.fetchone()
            if not row:
                return None
            d = dict(row)
            if not d.get("share_token"):
                tok = secrets.token_urlsafe(24)
                cur.execute(
                    "UPDATE generated_reports SET share_token = %s WHERE report_id = %s::uuid AND farm_id = %s",
                    (tok, report_id, farm_id),
                )
                conn.commit()
                d["share_token"] = tok
            return d
    finally:
        conn.close()


def verify_report_share_token_db(farm_id: str, report_id: str, share_token: str) -> dict[str, Any] | None:
    """Validate per-report share_token in Postgres cleanly without requiring user session cookie."""
    tok = (share_token or "").strip()
    if not tok:
        return None
    try:
        rep = get_report(farm_id, report_id)
    except Exception:
        return None
    if not rep:
        return None
    expected = (rep.get("share_token") or "").strip()
    if not expected:
        return None
    import hmac
    if not hmac.compare_digest(tok, expected):
        return None
    return rep


def parse_markdown_to_sections(markdown_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Parse chat Markdown (paragraphs, lists, pipe tables) into structured report sections."""
    lines = str(markdown_text or "").splitlines()
    sections: list[dict[str, Any]] = []
    text_buf: list[str] = []
    table_headers: list[str] = []
    table_rows: list[list[str]] = []
    current_heading = ""

    def flush_text():
        nonlocal text_buf, current_heading
        txt = "\n".join(text_buf).strip()
        text_buf = []
        if txt:
            sections.append({"heading": current_heading, "text": txt})
            current_heading = ""

    def flush_table():
        nonlocal table_headers, table_rows, current_heading
        if table_headers or table_rows:
            sections.append({"heading": current_heading, "headers": table_headers, "rows": table_rows})
            table_headers = []
            table_rows = []
            current_heading = ""

    for raw in lines:
        s = raw.strip()
        if s.startswith("|") and s.endswith("|"):
            flush_text()
            cells = [c.strip() for c in s[1:-1].split("|")]
            if all(re.fullmatch(r"[:\-\s]+", c or "-") for c in cells):
                continue
            if not table_headers:
                table_headers = cells
            else:
                table_rows.append(cells)
        else:
            flush_table()
            if re.match(r"^#{1,3}\s+", s):
                flush_text()
                current_heading = re.sub(r"^#{1,3}\s+", "", s).strip()
            elif s:
                text_buf.append(s)

    flush_table()
    flush_text()
    summary = ""
    if sections and "text" in sections[0] and len(sections) > 1 and not sections[0].get("heading"):
        summary = sections.pop(0)["text"]
    return summary, sections


def _clean_md_text(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\*\*(.*?)\*\*", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    return s.strip()


def _cow_tag_link(tag: str, farm_id: str | None = None, interactive: bool = True) -> str:
    clean = str(tag or "").strip().lstrip("#")
    if not clean:
        return ""
    if farm_id and interactive:
        href = f"/?farm={html.escape(farm_id)}&amp;cow={html.escape(clean)}"
        js_tag = clean.replace("'", "")
        return (
            f'<a class="tag-pill" href="{href}" target="_blank" rel="noopener" '
            f'onclick="return openReportCowCard(event, \'{js_tag}\')">#{html.escape(clean)}</a>'
        )
    return f'<span class="tag-pill">#{html.escape(clean)}</span>'


def _inline_html(
    text: str,
    farm_id: str | None = None,
    interactive: bool = True,
    is_cow_col: bool = False,
) -> str:
    raw = str(text or "").strip()
    if is_cow_col and re.fullmatch(r"#?\d{1,6}", raw):
        return _cow_tag_link(raw, farm_id=farm_id, interactive=interactive)
    s = html.escape(str(text or ""))
    s = re.sub(r"\*\*(.*?)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(
        r"#(\d{1,6})\b",
        lambda m: _cow_tag_link(m.group(1), farm_id=farm_id, interactive=interactive),
        s,
    )
    return s


def render_report_html(report: dict[str, Any], standalone_download: bool = False) -> str:
    farm_id = report["farm_id"]
    farm_name = report.get("farm_name") or f"משק {farm_id}"
    report_id = report["report_id"]
    title = report.get("title") or "דוח BakAI-II"
    subtitle = report.get("subtitle") or ""
    summary = report.get("summary") or ""
    created = str(report.get("created_at") or "")[:16].replace("T", " ")
    sections = report.get("sections") or []

    sec_html: list[str] = []
    for sec in sections:
        heading = sec.get("heading") or ""
        kpis = sec.get("kpis") or []
        text = sec.get("text") or ""
        headers = sec.get("headers") or []
        rows = sec.get("rows") or []

        parts: list[str] = ['<section class="sec">']
        interactive = not standalone_download
        if heading:
            parts.append(f"<h2>{html.escape(heading)}</h2>")
        if kpis:
            parts.append('<div class="kpi-row">')
            for k in kpis:
                parts.append(
                    f'<div class="kpi-box"><div class="kpi-lbl">{html.escape(str(k.get("label","")))}</div>'
                    f'<div class="kpi-val">{html.escape(str(k.get("value","")))}</div></div>'
                )
            parts.append("</div>")
        if text:
            bullets: list[str] = []
            paras: list[str] = []
            for ln in str(text).splitlines():
                t = ln.strip()
                if not t:
                    continue
                if re.match(r"^[-*•]\s+", t):
                    bullets.append(re.sub(r"^[-*•]\s+", "", t))
                else:
                    if bullets:
                        paras.append(
                            "<ul>"
                            + "".join(f"<li>{_inline_html(b, farm_id=farm_id, interactive=interactive)}</li>" for b in bullets)
                            + "</ul>"
                        )
                        bullets = []
                    paras.append(f"<p>{_inline_html(t, farm_id=farm_id, interactive=interactive)}</p>")
            if bullets:
                paras.append(
                    "<ul>"
                    + "".join(f"<li>{_inline_html(b, farm_id=farm_id, interactive=interactive)}</li>" for b in bullets)
                    + "</ul>"
                )
            parts.append("".join(paras))
        if sec.get("chart_svg"):
            parts.append(f'<div style="margin:12px 0 14px; padding:12px; background:#F8FAFC; border:1px solid #D6DFEA; border-radius:12px; overflow-x:auto;">{sec["chart_svg"]}</div>')
        if headers or rows:
            cow_cols = {
                idx
                for idx, h in enumerate(headers)
                if any(tok in str(h) for tok in ("אוזן", "פרה", "זיהוי בן בקר"))
            }
            parts.append('<div class="tbl-wrap"><table><thead><tr>')
            for h in headers:
                parts.append(f"<th>{_inline_html(h, farm_id=farm_id, interactive=False)}</th>")
            parts.append("</tr></thead><tbody>")
            for row in rows:
                cells = []
                for idx, c in enumerate(row):
                    wrap_cls = ' class="wrap"' if (isinstance(c, str) and len(c.strip()) > 26) else ""
                    cells.append(
                        f"<td{wrap_cls}>{_inline_html(c, farm_id=farm_id, interactive=interactive, is_cow_col=(idx in cow_cols))}</td>"
                    )
                parts.append("<tr>" + "".join(cells) + "</tr>")
            parts.append("</tbody></table></div>")
        parts.append("</section>")
        sec_html.append("".join(parts))

    toolbar = ""
    footer_nav = ""
    cow_drawer_html = ""
    home_href = f"/?farm={html.escape(farm_id)}"
    if not standalone_download:
        from urllib.parse import quote as _url_quote
        base_dl = f"/api/farms/{html.escape(farm_id)}/reports/{html.escape(report_id)}/download"
        st_tok = str(report.get("share_token") or "").strip()
        share_q = f"&share={html.escape(_url_quote(st_tok, safe=''))}" if st_tok else ""
        toolbar = f"""
        <div class="toolbar no-print">
          <a class="btn home-btn" href="{home_href}">🏠 דף הבית (חזרה לדף הפתיחה)</a>
          <button class="btn primary" onclick="window.print()">🖨️ הדפס / שמור כ-PDF</button>
          <a class="btn" href="{base_dl}?format=docx{share_q}">📄 הורד Word (.docx)</a>
          <a class="btn" href="{base_dl}?format=html{share_q}">🌐 הורד HTML</a>
          <a class="btn" href="{base_dl}?format=csv{share_q}">📊 הורד Excel (CSV)</a>
        </div>
        """
        footer_nav = f"""
        <div class="footer-nav no-print">
          <a class="btn home-btn" href="{home_href}">🏠 דף הבית — חזרה לדף הפתיחה</a>
        </div>
        """
        cow_drawer_html = f"""
        <div class="rep-backdrop no-print" id="repBackdrop" onclick="closeReportCowCard()"></div>
        <aside class="rep-drawer no-print" id="repCowDrawer" aria-hidden="true">
          <div class="rep-drawer-hdr">
            <h2 id="repCowTitle" style="margin:0; font-size:18px; color:#1B365D;">כרטיס פרה</h2>
            <div style="display:flex; align-items:center; gap:6px;">
              <a class="btn home-btn" style="padding:5px 10px; font-size:13px;" href="{home_href}">🏠 דף הבית</a>
              <button class="btn" style="padding:5px 10px;" onclick="closeReportCowCard()">סגור ✕</button>
            </div>
          </div>
          <div class="rep-drawer-body" id="repCowBody">
            <div style="color:#3c4f49;">בחר מספר פרה מהדוח.</div>
          </div>
        </aside>
        <div class="no-print" id="repEvModal" onclick="if(event.target===this) this.style.display='none'" style="display:none; position:fixed; inset:0; background:rgba(15,27,24,0.55); z-index:120; align-items:center; justify-content:center; padding:16px;">
          <div style="background:#fff; border:1px solid #dfe6e3; border-radius:14px; max-width:620px; width:100%; max-height:85vh; display:flex; flex-direction:column; overflow:hidden; box-shadow:0 20px 50px rgba(0,0,0,0.25);">
            <div style="padding:12px 16px; background:linear-gradient(135deg,#eef4f1 0%,#e3efe9 100%); border-bottom:1px solid #dfe6e3; display:flex; justify-content:space-between; align-items:center;">
              <strong id="repEvModalTitle" style="color:#1B365D; font-size:16px;">פרטי אירוע</strong>
              <button class="btn" style="padding:4px 10px;" onclick="document.getElementById('repEvModal').style.display='none'">סגור ✕</button>
            </div>
            <div id="repEvModalBody" style="padding:14px 16px; overflow-y:auto;"></div>
          </div>
        </div>
        <script>
        const REPORT_FARM_ID = {json.dumps(farm_id)};
        function escHtml(v) {{
          return String(v ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
        }}
        function fmtN(v, d = 1) {{
          if (v === null || v === undefined || v === '') return '—';
          const n = Number(v);
          return Number.isNaN(n) ? escHtml(v) : n.toLocaleString('he-IL', {{ maximumFractionDigits: d, minimumFractionDigits: d }});
        }}
        function closeReportCowCard() {{
          document.getElementById('repBackdrop')?.classList.remove('open');
          document.getElementById('repCowDrawer')?.classList.remove('open');
        }}
        async function openReportCowCard(evt, farmTag) {{
          if (evt && (evt.ctrlKey || evt.metaKey || evt.shiftKey || evt.button === 1)) return true;
          if (evt) evt.preventDefault();
          document.getElementById('repBackdrop').classList.add('open');
          document.getElementById('repCowDrawer').classList.add('open');
          document.getElementById('repCowTitle').textContent = 'כרטיס פרה #' + farmTag;
          const body = document.getElementById('repCowBody');
          body.innerHTML = '<div style="padding:16px; color:#3c4f49;">טוען נתוני פרה...</div>';
          try {{
            const resp = await fetch(`/api/farms/${{encodeURIComponent(REPORT_FARM_ID)}}/animals/${{encodeURIComponent(farmTag)}}`, {{ credentials: 'same-origin' }});
            if (!resp.ok) throw new Error('שגיאה ' + resp.status);
            const data = await resp.json();
            const c = data.cow || {{}};
            const s = c.snapshot || {{}};
            const lac = data.lactation_milk_summary || [];
            const evs = (data.recent_events || []).filter(ev => !['MILKING', 'HERD_SNAPSHOT', 'HERD_ALL_SNAPSHOT'].includes(ev.event_category));
            const fr = data.freshness || {{}};
            const milk = data.noa_milk_history || [];
            const comp = milk.find(m => m.fat_pct !== null || m.protein_pct !== null) || null;
            const dashUrl = `/?farm=${{encodeURIComponent(REPORT_FARM_ID)}}&cow=${{encodeURIComponent(farmTag)}}`;
            const drillUrl = `/api/farms/${{encodeURIComponent(REPORT_FARM_ID)}}/reports/drilldown?metric=animal_milk&farm_tag=${{encodeURIComponent(farmTag)}}`;
            body.innerHTML = `
              <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center;">
                <a class="btn primary" href="${{dashUrl}}">📈 פתח כרטיס מלא (גרף + זום)</a>
                <a class="btn" href="${{drillUrl}}" target="_blank" rel="noopener">📊 דוח תנובה מפורט</a>
                <a class="btn home-btn" href="{home_href}">🏠 דף הבית</a>
              </div>
              <div style="display:flex; flex-wrap:wrap; gap:6px;">
                <span class="tag-pill">${{escHtml(c.current_group || 'ללא קבוצה')}}</span>
                ${{c.marked_for_exit ? '<span class="tag-pill" style="background:#fdf3e3;color:#8a5c11;border-color:#e6c687;">מסומנת ליציאה</span>' : ''}}
                ${{c.needs_review ? `<span class="tag-pill" style="background:#fce8e6;color:#b3261e;border-color:#f3b7b2;">${{escHtml(c.review_reason || 'דורש בדיקה')}}</span>` : ''}}
              </div>
              ${{fr.is_stale && fr.warning ? `<div style="background:#fce8e6; border:1px solid #f3b7b2; color:#b3261e; border-radius:10px; padding:8px 12px; font-size:12.5px; font-weight:700;">⚠️ ${{escHtml(fr.warning)}}</div>` : ''}}
              <div class="rep-grid">
                <div class="rep-tile"><div>מספר ממשלתי</div><strong>${{escHtml(c.gov_id || '—')}}</strong></div>
                <div class="rep-tile"><div>תחלובה / ימי חליבה</div><strong>${{escHtml(s.lactation ?? '—')}} / ${{escHtml(s.days_in_milk ?? '—')}}</strong></div>
                <div class="rep-tile"><div>חמ"מ שבוע אחרון</div><strong style="color:#8b4513;">${{c.weekly_ecm !== null && c.weekly_ecm !== undefined ? fmtN(c.weekly_ecm, 1) + ' ק"ג' : '—'}}</strong></div>
                <div class="rep-tile"><div>חלב יום אחרון / רת"ס</div><strong style="color:#1d4ed8;">${{c.last_daily_yield !== null && c.last_daily_yield !== undefined ? fmtN(c.last_daily_yield, 1) + ' ק"ג' : '—'}} / ${{s.last_scc ?? '—'}}</strong></div>
                <div class="rep-tile"><div>שומן% / חלבון%</div><strong>${{comp && comp.fat_pct !== null ? fmtN(comp.fat_pct, 2) + '%' : '—'}} / ${{comp && comp.protein_pct !== null ? fmtN(comp.protein_pct, 2) + '%' : '—'}}</strong></div>
                <div class="rep-tile"><div>ימי הריון / הזרעה</div><strong>${{escHtml(s.days_pregnant ?? '—')}} / #${{escHtml(s.last_insemination_no ?? '—')}}</strong></div>
              </div>
              ${{lac.length ? `
                <div>
                  <h3 style="margin:6px 0; font-size:14px; color:#1B365D;">סיכום תחלובות (חלב וחמ"מ)</h3>
                  <div class="tbl-wrap"><table style="font-size:12px;">
                    <thead><tr><th>תח׳</th><th>ימים</th><th style="color:#1d4ed8">ממוצע חלב</th><th style="color:#8b4513">ממוצע חמ"מ</th><th>שומן%</th><th>חלבון%</th></tr></thead>
                    <tbody>${{lac.map(l => `<tr><td><b>${{escHtml(l.lactation)}}</b></td><td>${{escHtml(l.days_recorded)}}</td><td style="color:#1d4ed8">${{fmtN(l.avg_milk, 1)}}</td><td style="color:#8b4513">${{l.avg_ecm !== null ? fmtN(l.avg_ecm, 1) : '—'}}</td><td>${{l.avg_fat_pct !== null ? fmtN(l.avg_fat_pct, 2) + '%' : '—'}}</td><td>${{l.avg_protein_pct !== null ? fmtN(l.avg_protein_pct, 2) + '%' : '—'}}</td></tr>`).join('')}}</tbody>
                  </table></div>
                </div>` : ''}}
              <div>
                <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px; margin:6px 0;">
                  <h3 style="margin:0; font-size:14px; color:#1B365D;">אירועי ממשק ובריאות (${{evs.length}})</h3>
                  <div style="display:flex; flex-wrap:wrap; gap:4px;" id="repEvTabs">
                    <button class="btn primary" style="padding:3px 9px; font-size:11.5px;" data-rep-grp="all" onclick="filterRepCowEvents('all')">הכל (${{evs.length}})</button>
                    <button class="btn" style="padding:3px 9px; font-size:11.5px;" data-rep-grp="health" onclick="filterRepCowEvents('health')">בריאות/טיפולים (${{evs.filter(e => (e.event_groups || ['health']).includes('health')).length}})</button>
                    <button class="btn" style="padding:3px 9px; font-size:11.5px;" data-rep-grp="gynecology" onclick="filterRepCowEvents('gynecology')">גניקולוגיים (${{evs.filter(e => (e.event_groups || []).includes('gynecology')).length}})</button>
                  </div>
                </div>
                <div id="repCowEventsList" style="display:flex; flex-direction:column; gap:6px;"></div>
              </div>
            `;
            window.__repCowEvents = evs;
            filterRepCowEvents('all');
          }} catch (err) {{
            body.innerHTML = '<div style="padding:16px; color:#b3261e;">שגיאה בטעינת כרטיס פרה: ' + escHtml(err.message) + '</div>';
          }}
          return false;
        }}
        function cleanRepEvVal(v) {{
          if (v === null || v === undefined) return '';
          let s = String(v).trim();
          const md = s.match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}}) 00:00:00$/);
          if (md) return `${{md[3]}}/${{md[2]}}/${{md[1]}}`;
          const mt = s.match(/^1899-12-31 (\\d{{2}}:\\d{{2}})(?::\\d{{2}})?$/);
          if (mt) return mt[1];
          return s;
        }}
        function openRepEventModal(evt, idx) {{
          if (evt) {{ evt.preventDefault(); evt.stopPropagation(); }}
          const ev = (window.__repCowEvents || [])[idx];
          if (!ev) return false;
          const p = ev.payload || {{}};
          const f = (p.fields && typeof p.fields === 'object') ? p.fields : p;
          const skip = new Set(['#', 'סמן', 'fields', 'event_type']);
          const entries = [];
          const seen = new Set();
          if (ev.insem_meta) {{
            const im = ev.insem_meta;
            if (im.bull_name || im.bull_id) {{
              entries.push(['שם הפר', `${{im.bull_name || '—'}}${{im.bull_id ? ' (#' + im.bull_id + ')' : ''}}${{im.breed ? ' · ' + im.breed : ''}}`]);
              seen.add('שם פר');
            }}
            if (im.embryo_ecm_label) {{
              entries.push(['חמ"מ עובר צפוי', im.embryo_ecm_label]);
              seen.add('חמ"מ עובר צפוי');
            }}
          }}
          const isNoTx = (v) => {{ const s = String(v ?? '').trim(); return !s || /^(כללי|ללא|ללא טיפול|ללא תרופה|אין|אין טיפול|אין תרופה|none|null|-|—)$/i.test(s); }};
          if (ev.vet_meta) {{
            const vm = ev.vet_meta;
            if (vm.reason) {{
              entries.push(['סיבת זימון', `${{vm.reason}}${{vm.visit_type ? ' (' + vm.visit_type + ')' : ''}}`]);
              seen.add('סיבת זימון'); seen.add('תאור סיבה');
            }}
            (vm.results || []).forEach((res) => {{
              if (res.diagnosis) entries.push(['אבחנה (תוצאת ביקור)', res.diagnosis]);
              if (!isNoTx(res.treatment)) entries.push(['טיפול (תוצאת ביקור)', res.treatment]);
              if (!isNoTx(res.medication)) entries.push(['תרופה', res.medication]);
              if (res.vet_name) entries.push(['רופא מטפל', res.vet_name]);
              if (res.notes) entries.push(['הערות רופא', res.notes]);
            }});
          }}
          for (const [k, v] of Object.entries(f || {{}})) {{
            if (skip.has(k) || seen.has(k)) continue;
            const cv = cleanRepEvVal(v);
            if (!cv) continue;
            if ((k === 'טיפול' || k === 'תרופה') && isNoTx(cv)) continue;
            seen.add(k);
            entries.push([k, cv]);
          }}
          document.getElementById('repEvModalTitle').textContent = `${{ev.event_category}} · ${{ev.date}}`;
          document.getElementById('repEvModalBody').innerHTML = entries.length
            ? `<table><thead><tr><th>שדה</th><th>ערך</th></tr></thead><tbody>${{entries.map(([k,v]) => `<tr><td><b>${{escHtml(k)}}</b></td><td>${{escHtml(v)}}</td></tr>`).join('')}}</tbody></table>`
            : '<div>אין פרטים נוספים.</div>';
          document.getElementById('repEvModal').style.display = 'flex';
          return false;
        }}
        function filterRepCowEvents(grp) {{
          const list = window.__repCowEvents || [];
          document.querySelectorAll('#repEvTabs button[data-rep-grp]').forEach(b => {{
            b.classList.toggle('primary', b.dataset.repGrp === grp);
          }});
          const filtered = grp === 'all' ? list : list.filter(ev => (ev.event_groups || ['health']).includes(grp));
          const host = document.getElementById('repCowEventsList');
          if (!host) return;
          host.innerHTML = filtered.slice(0, 30).map(ev => {{
            const idx = list.indexOf(ev);
            const f = (ev.payload && ev.payload.fields) || ev.payload || {{}};
            let det = '';
            if (ev.event_category === 'INSEM' || ev.event_category === 'INSEMINATION') {{
              const im = ev.insem_meta || {{}};
              const bn = im.bull_name || cleanRepEvVal(f['שם פר']) || '—';
              const bid = im.bull_id || cleanRepEvVal(f['מספר פר']);
              det = `פר: <b>${{escHtml(bn)}}</b>${{bid ? ' (#' + escHtml(bid) + ')' : ''}}${{im.embryo_ecm_label ? ' · חמ"מ עובר צפוי: <b style="color:#8b4513;">' + escHtml(im.embryo_ecm_label) + '</b>' : ''}}`;
            }} else if (ev.event_category === 'VET_VISIT' || ev.event_category === 'VET_VISIT_DETAIL') {{
              const vm = ev.vet_meta || {{}};
              const rsn = vm.reason || cleanRepEvVal(f['סיבת זימון']) || cleanRepEvVal(f['תאור סיבה']) || 'ביקור רופא';
              const isNoTx = (v) => {{ const s = String(v ?? '').trim(); return !s || /^(כללי|ללא|ללא טיפול|ללא תרופה|אין|אין טיפול|אין תרופה|none|null|-|—)$/i.test(s); }};
              const resTxt = (vm.results || []).map(r => [
                r.diagnosis ? `אבחנה: <b>${{escHtml(r.diagnosis)}}</b>` : '',
                !isNoTx(r.treatment) ? `טיפול: <b>${{escHtml(r.treatment)}}</b>${{(!isNoTx(r.medication)) ? ' (' + escHtml(r.medication) + ')' : ''}}` : (!isNoTx(r.medication) ? `תרופה: <b>${{escHtml(r.medication)}}</b>` : ''),
              ].filter(Boolean).join(' · ')).filter(Boolean).join(' | ');
              det = `זימון: <b>${{escHtml(rsn)}}</b>${{resTxt ? ' → ' + resTxt : ''}}`;
            }} else if (ev.event_category === 'DIAG_TREAT') {{
              const isNoTx = (v) => {{ const s = String(v ?? '').trim(); return !s || /^(כללי|ללא|ללא טיפול|ללא תרופה|אין|אין טיפול|אין תרופה|none|null|-|—)$/i.test(s); }};
              const dsc = cleanRepEvVal(f['תאור הארוע']);
              const rx = (lbl) => {{
                const m = dsc.match(new RegExp(`(?:^|,)\\s*${{lbl}}:\\s*(.+?)(?=(?:,\\s*(?:אבחנה|תרופה|טיפול|הערות|רופא|סיבת זימון):)|$)`));
                return m ? m[1].trim() : '';
              }};
              const diag = cleanRepEvVal(f['אבחנה']) || rx('אבחנה');
              const tr = cleanRepEvVal(f['טיפול']) || rx('טיפול');
              const md = cleanRepEvVal(f['תרופה']) || rx('תרופה');
              const nt = cleanRepEvVal(f['הערות']) || rx('הערות');
              det = [
                diag ? `אבחנה: <b>${{escHtml(diag)}}</b>` : '',
                !isNoTx(tr) ? `טיפול: <b>${{escHtml(tr)}}</b>` : '',
                !isNoTx(md) ? `תרופה: <b>${{escHtml(md)}}</b>` : '',
                nt ? `הערות: ${{escHtml(nt)}}` : '',
              ].filter(Boolean).join(' · ') || escHtml(dsc || ev.event_category);
            }} else {{
              det = escHtml([f['אבחנה'], f['טיפול'], f['תרופה'], f['תאור הארוע']].filter(Boolean).map(cleanRepEvVal).join(' · ') || ev.event_category);
            }}
            const extraCount = Object.entries(f).filter(([k,v]) => v && k !== '#' && k !== 'סמן').length + ((ev.vet_meta && (ev.vet_meta.results || []).length) ? 2 : 0);
            const hasMore = extraCount > 3;
            const gtags = (ev.event_groups || ['health']).map(g => g === 'gynecology' ? 'גניקולוגי' : 'בריאות').join(' · ');
            return `<div onclick="${{hasMore ? `openRepEventModal(event, ${{idx}})` : ''}}" style="border:1px solid #dfe6e3; border-radius:8px; padding:7px 10px; background:#fbfdfc; font-size:12px; ${{hasMore ? 'cursor:pointer;' : ''}}"><div><b>${{escHtml(ev.date)}}</b> · ${{escHtml(ev.event_category)}} <span style="color:#2B4C7E; font-size:11px;">(${{escHtml(gtags)}})</span> ${{hasMore ? `<a href="#" onclick="return openRepEventModal(event, ${{idx}})" style="color:#1B365D; font-weight:700; margin-right:6px;">🔍 כל הפרטים (${{extraCount}})</a>` : ''}}</div><div style="color:#3c4f49;">${{det}}</div></div>`;
          }}).join('') || '<div style="color:#3c4f49;">אין אירועים בקטגוריה זו.</div>';
        }}
        function parseRepCellVal(td) {{
          if (!td) return {{ empty: true, num: null, text: '' }};
          const ds = td.getAttribute('data-sort');
          const raw = (ds !== null ? ds : (td.textContent || '')).trim();
          if (!raw || raw === '—' || raw === '-') return {{ empty: true, num: null, text: '' }};
          const iso = raw.match(/^(\\d{{4}})-(\\d{{2}})-(\\d{{2}})/);
          if (iso) return {{ empty: false, num: Number(iso[1] + iso[2] + iso[3]), text: raw }};
          const il = raw.match(/^(\\d{{1,2}})\\/(\\d{{1,2}})\\/(\\d{{4}})$/);
          if (il) return {{ empty: false, num: Number(il[3] + il[2].padStart(2,'0') + il[1].padStart(2,'0')), text: raw }};
          const numClean = raw.replace(/[#,%]/g, '').replace(/ק"ג|ל'|אלף|ש׳|ח׳|י׳/g, '').trim();
          if (/^-?\\d+(\\.\\d+)?$/.test(numClean)) return {{ empty: false, num: Number(numClean), text: raw }};
          if (raw === 'V' || raw === '✓') return {{ empty: false, num: 1, text: raw }};
          return {{ empty: false, num: null, text: raw }};
        }}
        document.addEventListener('click', function(evt) {{
          const th = evt.target && evt.target.closest ? evt.target.closest('table thead th') : null;
          if (!th) return;
          const table = th.closest('table');
          if (!table) return;
          const tbody = table.querySelector('tbody');
          if (!tbody) return;
          const ths = Array.from(th.parentElement.children);
          const colIdx = ths.indexOf(th);
          if (colIdx < 0) return;
          const rows = Array.from(tbody.querySelectorAll('tr'));
          if (rows.length <= 1) return;
          const curDir = th.getAttribute('data-sort-dir');
          const nextDir = curDir === 'asc' ? 'desc' : 'asc';
          ths.forEach(h => {{ h.removeAttribute('data-sort-dir'); h.classList.remove('sort-asc', 'sort-desc'); }});
          th.setAttribute('data-sort-dir', nextDir);
          th.classList.add(nextDir === 'asc' ? 'sort-asc' : 'sort-desc');
          rows.sort((ra, rb) => {{
            const a = parseRepCellVal(ra.children[colIdx]);
            const b = parseRepCellVal(rb.children[colIdx]);
            if (a.empty && b.empty) return 0;
            if (a.empty) return 1;
            if (b.empty) return -1;
            let cmp = 0;
            if (a.num !== null && b.num !== null) cmp = a.num - b.num;
            else cmp = a.text.localeCompare(b.text, 'he', {{ numeric: true }});
            return nextDir === 'asc' ? cmp : -cmp;
          }});
          const hasIndexCol = ths[0] && ths[0].textContent.replace(/[▲▼\\s]/g, '').trim() === '#';
          rows.forEach((r, idx) => {{
            tbody.appendChild(r);
            if (hasIndexCol && colIdx !== 0 && r.children[0]) r.children[0].textContent = String(idx + 1);
          }});
        }});
        </script>
        """

    return f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta name="theme-color" content="#1B365D">
<link rel="icon" type="image/png" href="/logo-512.png">
<link rel="apple-touch-icon" href="/logo-512.png">
<title>{html.escape(title)} | {html.escape(farm_name)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Heebo:wght@300;400;600;800&display=swap" rel="stylesheet">
<style>
  @page {{ size: A4; margin: 14mm; }}
  * {{ box-sizing: border-box; }}
  html {{
    max-width: 100%;
    overflow-x: clip;
  }}
  body {{
    font-family: "Heebo", system-ui, -apple-system, "Segoe UI", Arial, sans-serif;
    background: radial-gradient(1200px 600px at 100% -10%, #e3efe9 0%, transparent 60%), #F7F5EF;
    color: #0f1b18;
    margin: 0;
    padding: 24px 16px;
    direction: rtl;
    max-width: 100%;
    overflow-x: clip;
  }}
  .page {{
    max-width: 960px;
    width: 100%;
    min-width: 0;
    overflow-x: hidden;
    margin: 0 auto;
    background: #ffffff;
    border: 1px solid #dfe6e3;
    border-radius: 18px;
    padding: 28px 32px;
    box-shadow: 0 12px 36px rgba(15, 27, 24, 0.06);
  }}
  .toolbar {{
    max-width: 960px;
    margin: 0 auto 14px auto;
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
  }}
  .btn {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 9px 15px;
    border-radius: 12px;
    border: 1px solid #dfe6e3;
    background: #ECEFF1;
    color: #1B365D;
    font-family: inherit;
    font-size: 14px;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
  }}
  .btn:hover {{ background: #EFF4FA; border-color: #B6C7DE; }}
  .btn.primary {{ background: #1B365D; color: #ffffff; border-color: #1B365D; }}
  .btn.primary:hover {{ background: #2B4C7E; border-color: #2B4C7E; }}
  .btn.home-btn {{ background: #e3efe9; color: #1B365D; border-color: #B6C7DE; font-weight: 700; }}
  .btn.home-btn:hover {{ background: #cde4da; border-color: #1B365D; }}
  .footer-nav {{ max-width: 960px; margin: 14px auto 0 auto; display: flex; justify-content: flex-start; gap: 10px; }}
  .hdr {{
    border-bottom: 2px solid #1B365D;
    padding-bottom: 14px;
    margin-bottom: 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    flex-wrap: wrap;
    gap: 12px;
  }}
  .hdr-brand {{
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    min-width: 0;
    max-width: 100%;
    width: 100%;
    gap: 10px 12px;
  }}
  .hdr-brand > div:not(.bakai-logo) {{
    flex: 1 1 210px;
    min-width: 0;
  }}
  .bakai-logo {{
    width: 48px;
    height: 48px;
    border-radius: 50%;
    background: #ffffff;
    border: 1px solid #EFF4FA;
    overflow: hidden;
    color: #1B365D;
    display: grid;
    place-items: center;
    font-weight: 800;
    font-size: 18px;
    flex: 0 0 auto;
  }}
  .bakai-logo img {{ width: 100%; height: 100%; object-fit: contain; display: block; }}
  .hdr h1 {{ margin: 0; font-size: 22px; font-weight: 800; color: #1B365D; line-height: 1.25; }}
  .hdr .sub {{ color: #3c4f49; font-size: 14px; margin-top: 4px; overflow-wrap: anywhere; word-break: break-word; }}
  .hdr .meta {{ color: #3c4f49; font-size: 12px; text-align: left; font-variant-numeric: tabular-nums; }}
  .summary {{
    background: #eef4f1;
    border: 1px solid #b9cfc7;
    border-radius: 14px;
    padding: 12px 16px;
    margin-bottom: 20px;
    font-size: 14px;
    line-height: 1.6;
  }}
  .sec {{ margin-bottom: 22px; }}
  .sec h2 {{ font-size: 16px; font-weight: 800; margin: 0 0 10px 0; color: #1B365D; border-bottom: 1px solid #dfe6e3; padding-bottom: 6px; }}
  .kpi-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 12px; }}
  .kpi-box {{ background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 12px; padding: 10px 12px; }}
  .kpi-lbl {{ font-size: 12px; color: #3c4f49; }}
  .kpi-val {{ font-size: 18px; font-weight: 800; margin-top: 3px; font-variant-numeric: tabular-nums; color: #1B365D; }}
  p {{ margin: 6px 0; line-height: 1.65; font-size: 14px; }}
  ul {{ margin: 6px 0; padding-right: 20px; line-height: 1.65; font-size: 14px; }}
  .tbl-wrap {{ max-width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin-top: 8px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; text-align: right; font-variant-numeric: tabular-nums; }}
  th, td {{ border: 1px solid #dfe6e3; padding: 6px 7px; }}
  td {{ white-space: nowrap; }}
  td.wrap {{ white-space: normal; min-width: 130px; }}
  th {{ background: #eef4f1; color: #1B365D; font-weight: 700; white-space: normal; font-size: 12px; line-height: 1.2; cursor: pointer; user-select: none; }}
  th:hover {{ background: #dfeae5; }}
  th.sort-asc::after {{ content: " ▲"; font-size: 10px; }}
  th.sort-desc::after {{ content: " ▼"; font-size: 10px; }}
  tbody tr:nth-child(even) {{ background: #fbfdfc; }}
  .tag-pill {{ display: inline-block; background: #EFF4FA; color: #1B365D; border: 1px solid #B6C7DE; border-radius: 999px; padding: 1px 8px; font-weight: 700; text-decoration: none; cursor: pointer; }}
  a.tag-pill:hover {{ background: #b2dfdb; color: #1B365D; border-color: #1B365D; }}
  .rep-backdrop {{ position: fixed; inset: 0; background: rgba(15, 27, 24, 0.35); z-index: 60; display: none; }}
  .rep-backdrop.open {{ display: block; }}
  .rep-drawer {{ position: fixed; top: 0; left: 0; bottom: 0; width: min(560px, 100%); max-width: 100%; background: #ffffff; border-right: 1px solid #dfe6e3; box-shadow: 8px 0 32px rgba(15, 27, 24, 0.16); z-index: 70; display: flex; flex-direction: column; transform: translateX(-100%); transition: transform 0.18s ease-out; }}
  .rep-drawer.open {{ transform: translateX(0); }}
  .rep-drawer-hdr {{ padding: 14px 18px; background: linear-gradient(135deg, #eef4f1 0%, #e3efe9 100%); border-bottom: 1px solid #dfe6e3; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-shrink: 0; }}
  .rep-drawer-body {{ flex: 1; min-width: 0; overflow-x: hidden; overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }}
  .rep-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .rep-tile {{ min-width: 0; overflow-wrap: anywhere; background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 10px; padding: 8px 10px; font-size: 12px; color: #3c4f49; }}
  .rep-tile strong {{ display: block; font-size: 15px; color: #0f1b18; margin-top: 2px; overflow-wrap: anywhere; }}
  @media (max-width: 640px) {{
    body {{ padding: 10px 8px; }}
    .toolbar {{ gap: 6px; margin-bottom: 10px; }}
    .toolbar .btn {{ padding: 7px 10px; font-size: 12.5px; }}
    .page {{ padding: 14px 12px; border-radius: 12px; }}
    .hdr {{ padding-bottom: 10px; margin-bottom: 14px; }}
    .hdr h1 {{ font-size: 18px; line-height: 1.3; }}
    .hdr .meta {{ text-align: right; width: 100%; }}
    .rep-drawer {{ inset: 0; width: 100%; max-width: 100%; border-right: none; }}
    .rep-drawer-hdr {{ padding: 10px 12px; }}
    .rep-drawer-body {{ padding: 12px; }}
    .rep-grid {{ gap: 6px; }}
    .rep-tile strong {{ font-size: 13.5px; }}
  }}
  @media print {{
    html, body {{ overflow: visible; max-width: none; }}
    body {{ background: #ffffff; padding: 0; }}
    .page {{ box-shadow: none; border: none; padding: 0; max-width: 100%; }}
    .no-print {{ display: none !important; }}
    tr {{ break-inside: avoid; }}
  }}
</style>
</head>
<body>
  {toolbar}
  <article class="page">
    <header class="hdr">
      <div class="hdr-brand">
        {f'<a class="bakai-logo" href="{home_href}" title="דף הבית — חזרה לדף הפתיחה" style="text-decoration:none;"><img src="/logo.png" alt="בקאי"></a>' if not standalone_download else '<div class="bakai-logo">בק</div>'}
        <div>
          <h1>{html.escape(title)}</h1>
          {f'<div class="sub">{html.escape(subtitle)}</div>' if subtitle else ''}
        </div>
      </div>
      <div class="meta">
        <div><strong>{html.escape(farm_name)}</strong> ({html.escape(farm_id)})</div>
        <div>הופק: {html.escape(created)}</div>
        <div>גרסת מערכת: <span dir="ltr">{html.escape(BAKAI_VERSION_DISPLAY)}</span></div>
      </div>
    </header>
    {f'<div class="summary">{_inline_html(summary, farm_id=farm_id, interactive=(not standalone_download))}</div>' if summary else ''}
    {''.join(sec_html)}
  </article>
  {footer_nav}
  {cow_drawer_html}
  {'' if standalone_download else '<script src="/static/bakai_version.js"></script>'}
</body>
</html>"""


def _docx_paragraph(text: str, bold: bool = False, size_half_pt: int = 22, color: str | None = None, space_after: int = 120) -> str:
    rpr = [f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/><w:rtl/>']
    if bold:
        rpr.append("<w:b/><w:bCs/>")
    if color:
        rpr.append(f'<w:color w:val="{color}"/>')
    return (
        f'<w:p><w:pPr><w:bidi/><w:spacing w:after="{space_after}"/></w:pPr>'
        f'<w:r><w:rPr>{"".join(rpr)}</w:rPr>'
        f'<w:t xml:space="preserve">{xml_escape(text)}</w:t></w:r></w:p>'
    )


def _docx_table(headers: list[str], rows: list[list[Any]]) -> str:
    col_count = max(len(headers), max((len(r) for r in rows), default=0), 1)
    grid = "".join('<w:gridCol w:w="1800"/>' for _ in range(col_count))
    borders = (
        "<w:tblBorders>"
        '<w:top w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>'
        '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="CBD5E1"/>'
        '<w:left w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:right w:val="single" w:sz="4" w:space="0" w:color="CBD5E1"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        "</w:tblBorders>"
    )
    tbl_pr = f'<w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:bidiVisual/>{borders}</w:tblPr>'

    def make_row(cells: list[Any], is_header: bool = False) -> str:
        padded = list(cells) + [""] * (col_count - len(cells))
        xml_cells = []
        for c in padded[:col_count]:
            shd = '<w:shd w:val="clear" w:color="auto" w:fill="E0F2FE"/>' if is_header else ""
            txt = _clean_md_text(str(c if c is not None else ""))
            p = _docx_paragraph(txt, bold=is_header, size_half_pt=20, color="0C4A6E" if is_header else None, space_after=40)
            xml_cells.append(f'<w:tc><w:tcPr>{shd}<w:tcMar><w:top w:w="80" w:type="dxa"/><w:bottom w:w="80" w:type="dxa"/><w:left w:w="100" w:type="dxa"/><w:right w:w="100" w:type="dxa"/></w:tcMar></w:tcPr>{p}</w:tc>')
        tr_pr = "<w:trPr><w:tblHeader/></w:trPr>" if is_header else ""
        return f"<w:tr>{tr_pr}{''.join(xml_cells)}</w:tr>"

    row_xml = ([make_row(headers, is_header=True)] if headers else []) + [make_row(r, is_header=False) for r in rows]
    return f"<w:tbl>{tbl_pr}<w:tblGrid>{grid}</w:tblGrid>{''.join(row_xml)}</w:tbl>"


def render_report_docx(report: dict[str, Any]) -> bytes:
    """Build a valid RTL Hebrew .docx OOXML document using Python stdlib zipfile."""
    farm_id = report["farm_id"]
    farm_name = report.get("farm_name") or f"משק {farm_id}"
    title = report.get("title") or "דוח BakAI-II"
    subtitle = report.get("subtitle") or ""
    summary = report.get("summary") or ""
    created = str(report.get("created_at") or "")[:16].replace("T", " ")

    body_parts: list[str] = [
        _docx_paragraph(title, bold=True, size_half_pt=32, color="0369A1", space_after=80),
        _docx_paragraph(f"{farm_name} ({farm_id}) · הופק בתאריך {created}" + (f" · {subtitle}" if subtitle else ""), size_half_pt=19, color="475569", space_after=180),
    ]
    if summary:
        body_parts.append(_docx_paragraph(_clean_md_text(summary), size_half_pt=22, space_after=180))

    for sec in report.get("sections") or []:
        if sec.get("heading"):
            body_parts.append(_docx_paragraph(_clean_md_text(sec["heading"]), bold=True, size_half_pt=25, color="0369A1", space_after=100))
        if sec.get("kpis"):
            kpi_line = " | ".join(f"{k.get('label','')}: {k.get('value','')}" for k in sec["kpis"])
            body_parts.append(_docx_paragraph(kpi_line, bold=True, size_half_pt=21, space_after=120))
        if sec.get("text"):
            for ln in str(sec["text"]).splitlines():
                if ln.strip():
                    body_parts.append(_docx_paragraph(_clean_md_text(ln), size_half_pt=21, space_after=90))
        if sec.get("headers") or sec.get("rows"):
            body_parts.append(_docx_table(sec.get("headers") or [], sec.get("rows") or []))
            body_parts.append(_docx_paragraph("", size_half_pt=12, space_after=120))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f'<w:body>{"".join(body_parts)}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1000" w:right="1000" w:bottom="1000" w:left="1000"/></w:sectPr>'
        "</w:body></w:document>"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>'
        "</Relationships>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels.encode("utf-8"))
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


def render_report_csv(report: dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([report.get("title") or "דוח BakAI-II", report.get("farm_name") or report["farm_id"]])
    if report.get("summary"):
        writer.writerow([_clean_md_text(report["summary"])])
    for sec in report.get("sections") or []:
        if sec.get("heading"):
            writer.writerow([])
            writer.writerow([_clean_md_text(sec["heading"])])
        if sec.get("headers"):
            writer.writerow([_clean_md_text(str(h)) for h in sec["headers"]])
        for row in sec.get("rows") or []:
            writer.writerow([_clean_md_text(str(c if c is not None else "")) for c in row])
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


def render_cattleeye_report_html(
    farm_id: str,
    report_id: str,
    title: str,
    subtitle: str,
    summary: str,
    ce_data: dict[str, Any],
) -> str:
    """Render interactive CattleEye HTML report with unified filter tabs, urgency rank, sparklines, expanded chart modal, and latest video link."""
    home_href = f"/?farm={html.escape(farm_id)}"
    base_dl = f"/api/farms/{html.escape(farm_id)}/reports/{html.escape(report_id)}/download"
    st = ce_data.get("stats") or {}
    all_rows = ce_data.get("all_latest") or []
    vet_watch = ce_data.get("vet_watch") or []
    excluded_trims = ce_data.get("excluded_recent_trims") or []

    payload_json = json.dumps(
        {
            "farm_id": farm_id,
            "as_of_date": ce_data.get("as_of_date"),
            "stats": st,
            "rows": all_rows,
            "vet_watch": vet_watch,
            "excluded_recent_trims": excluded_trims,
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")

    tpl = r"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>__TITLE__</title>
<link rel="icon" type="image/png" href="/logo-512.png">
<script src="/static/bakai_version.js"></script>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Heebo:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>
  * { box-sizing: border-box; }
  body {
    margin: 0; padding: 20px;
    font-family: 'Heebo', 'Segoe UI', Arial, sans-serif;
    background: #F7F5EF; color: #0f1b18; direction: rtl;
  }
  .toolbar, .page { max-width: 1280px; margin: 0 auto 14px auto; }
  .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .page {
    background: #ffffff; border: 1px solid #dfe6e3; border-radius: 16px;
    padding: 24px 28px; box-shadow: 0 1px 2px rgba(15, 27, 24, 0.05);
  }
  .btn {
    padding: 8px 14px; border-radius: 999px; border: 1px solid #dfe6e3;
    background: #ffffff; color: #0f1b18; font-weight: 600; font-size: 13px;
    cursor: pointer; text-decoration: none; display: inline-flex; align-items: center; gap: 6px;
    font-family: inherit;
  }
  .btn:hover { background: #EFF4FA; border-color: #B6C7DE; }
  .btn.primary { background: #1B365D; color: #ffffff; border-color: #1B365D; }
  .btn.primary:hover { background: #2B4C7E; }
  .btn.home-btn { background: #e3efe9; color: #1B365D; border-color: #B6C7DE; font-weight: 700; }
  .hdr {
    border-bottom: 2px solid #1B365D; padding-bottom: 14px; margin-bottom: 16px;
    display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px;
  }
  .hdr-brand { display: flex; align-items: center; gap: 12px; }
  .bakai-logo {
    width: 48px; height: 48px; border-radius: 50%; background: #ffffff;
    border: 1px solid #EFF4FA; overflow: hidden; display: grid; place-items: center; flex: 0 0 auto;
  }
  .bakai-logo img { width: 100%; height: 100%; object-fit: contain; display: block; }
  .hdr h1 { margin: 0; font-size: 22px; font-weight: 800; color: #1B365D; }
  .hdr .sub { color: #3c4f49; font-size: 13.5px; margin-top: 3px; }
  .summary {
    background: #eef4f1; border: 1px solid #b9cfc7; border-radius: 12px;
    padding: 10px 14px; margin-bottom: 16px; font-size: 13.5px;
  }
  .kpi-row {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(135px, 1fr));
    gap: 10px; margin-bottom: 16px;
  }
  .kpi-box {
    background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 12px; padding: 9px 12px;
    cursor: pointer; transition: border-color 0.15s;
  }
  .kpi-box:hover { border-color: #2B4C7E; }
  .kpi-lbl { font-size: 12px; color: #3c4f49; }
  .kpi-val { font-size: 19px; font-weight: 800; margin-top: 2px; color: #1B365D; font-variant-numeric: tabular-nums; }
  .filter-bar {
    display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
    gap: 10px; margin-bottom: 12px;
  }
  .tab-group { display: flex; flex-wrap: wrap; gap: 6px; }
  .f-tab {
    padding: 7px 13px; border-radius: 999px; border: 1px solid #cbd5e1;
    background: #ffffff; color: #1e293b; font-size: 13px; font-weight: 700;
    cursor: pointer; font-family: inherit;
  }
  .f-tab:hover { background: #eef4f1; border-color: #2B4C7E; }
  .f-tab.active { background: #1B365D; color: #ffffff; border-color: #1B365D; }
  .ce-search {
    padding: 7px 12px; border: 1px solid #cbd5e1; border-radius: 999px;
    font-size: 13px; min-width: 220px; font-family: inherit; direction: rtl;
  }
  .tbl-wrap { overflow-x: auto; border: 1px solid #dfe6e3; border-radius: 12px; }
  table { width: 100%; border-collapse: collapse; font-size: 12.5px; text-align: right; font-variant-numeric: tabular-nums; }
  th, td { border-bottom: 1px solid #dfe6e3; padding: 5px 6px; vertical-align: middle; white-space: nowrap; }
  td:last-child { white-space: normal; min-width: 140px; }
  th {
    background: #eef4f1; color: #1B365D; font-weight: 700; white-space: nowrap;
    cursor: pointer; user-select: none; position: sticky; top: 0; z-index: 2;
  }
  th:hover { background: #dfeae5; }
  th.sort-asc::after { content: " ▲"; font-size: 10px; }
  th.sort-desc::after { content: " ▼"; font-size: 10px; }
  tbody tr:hover { background: #f4faf7; }
  .tag-pill {
    display: inline-block; background: #EFF4FA; color: #1B365D; border: 1px solid #B6C7DE;
    border-radius: 999px; padding: 2px 9px; font-weight: 700; text-decoration: none; cursor: pointer;
  }
  .tag-pill:hover { background: #b2dfdb; border-color: #1B365D; }
  .urg-badge {
    display: inline-flex; align-items: center; gap: 4px; border-radius: 999px;
    padding: 2px 9px; font-weight: 800; font-size: 12px; white-space: nowrap;
  }
  .urg-high { background: #fef2f2; color: #b91c1c; border: 1px solid #fecaca; }
  .urg-med { background: #fffbeb; color: #b45309; border: 1px solid #fde68a; }
  .urg-zero { background: #EFF4FA; color: #2B4C7E; border: 1px solid #B6C7DE; }
  .ce-spark-btn {
    background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 2px 5px;
    cursor: pointer; display: inline-flex; align-items: center; gap: 4px;
  }
  .ce-spark-btn:hover { border-color: #2B4C7E; box-shadow: 0 1px 4px rgba(27, 54, 93, 0.14); }
  .vid-btn {
    padding: 3px 9px; border-radius: 999px; border: 1px solid #cbd5e1; background: #f8fafc;
    color: #0f172a; font-size: 12px; font-weight: 600; cursor: pointer; text-decoration: none;
    display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; font-family: inherit;
  }
  .vid-btn:hover { background: #e0f2fe; border-color: #0284c7; color: #0369a1; }
  .sec-sub { margin-top: 22px; }
  .sec-sub h2 { font-size: 16px; color: #1B365D; border-bottom: 1px solid #dfe6e3; padding-bottom: 6px; margin-bottom: 10px; }

  /* Expanded Trend Modal */
  .modal-backdrop {
    position: fixed; inset: 0; background: rgba(15, 27, 24, 0.5); z-index: 80;
    display: none; align-items: center; justify-content: center; padding: 16px;
  }
  .modal-backdrop.open { display: flex; }
  .modal-card {
    background: #ffffff; border-radius: 16px; max-width: 860px; width: 100%;
    max-height: 92vh; overflow-y: auto; box-shadow: 0 20px 50px rgba(0,0,0,0.25);
    border: 1px solid #dfe6e3;
  }
  .modal-hdr {
    padding: 14px 18px; background: linear-gradient(135deg, #eef4f1 0%, #e3efe9 100%);
    border-bottom: 1px solid #dfe6e3; display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap;
  }
  .modal-body { padding: 16px 18px; }
  .modal-stats { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
  .m-stat { background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 6px 10px; font-size: 12px; }
  .m-stat b { display: block; font-size: 14px; color: #0f172a; }
  .chart-wrap { position: relative; border: 1px solid #e2e8f0; border-radius: 12px; background: #ffffff; padding: 8px; }
  .chart-tooltip {
    position: absolute; pointer-events: none; background: rgba(15, 23, 42, 0.92); color: #fff;
    padding: 6px 10px; border-radius: 8px; font-size: 12px; display: none; z-index: 5; white-space: nowrap;
  }

  /* Cow Card Drawer */
  .rep-backdrop { position: fixed; inset: 0; background: rgba(15, 27, 24, 0.35); z-index: 90; display: none; }
  .rep-backdrop.open { display: block; }
  .rep-drawer {
    position: fixed; top: 0; left: 0; bottom: 0; width: min(560px, 100vw); background: #ffffff;
    border-right: 1px solid #dfe6e3; box-shadow: 8px 0 32px rgba(15, 27, 24, 0.16);
    z-index: 95; display: flex; flex-direction: column; transform: translateX(-100%); transition: transform 0.18s ease-out;
  }
  .rep-drawer.open { transform: translateX(0); }
  .rep-drawer-hdr {
    padding: 14px 18px; background: linear-gradient(135deg, #eef4f1 0%, #e3efe9 100%);
    border-bottom: 1px solid #dfe6e3; display: flex; align-items: center; justify-content: space-between; gap: 10px;
  }
  .rep-drawer-body { flex: 1; overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }
  .rep-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }
  .rep-tile { background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 10px; padding: 8px 10px; font-size: 12px; color: #3c4f49; }
  .rep-tile strong { display: block; font-size: 15px; color: #0f1b18; margin-top: 2px; }

  @media print {
    body { background: #ffffff; padding: 0; }
    .no-print { display: none !important; }
    .page { box-shadow: none; border: none; padding: 0; max-width: 100%; }
  }
</style>
</head>
<body>
  <div class="toolbar no-print">
    <a class="btn home-btn" href="__HOME_HREF__">🏠 דף הבית (חזרה לדף הפתיחה)</a>
    <button class="btn primary" onclick="window.print()">🖨️ הדפס / שמור כ-PDF</button>
    <a class="btn" href="__BASE_DL__?format=docx">📄 הורד Word (.docx)</a>
    <a class="btn" href="__BASE_DL__?format=csv">📊 הורד Excel (CSV)</a>
  </div>

  <article class="page">
    <header class="hdr">
      <div class="hdr-brand">
        <a class="bakai-logo" href="__HOME_HREF__" title="דף הבית"><img src="/logo.png" alt="בקאי"></a>
        <div>
          <h1>__TITLE__</h1>
          <div class="sub">__SUBTITLE__</div>
        </div>
      </div>
      <div style="font-size:12px; color:#3c4f49;">משק __FARM_ID__ · עדכון אחרון: <b id="ceAsOf">—</b> · <span dir="ltr">__VERSION__</span></div>
    </header>

    <div class="summary">__SUMMARY__</div>

    <div class="kpi-row">
      <div class="kpi-box" onclick="setCeFilter('all')"><div class="kpi-lbl">סה״כ פרות</div><div class="kpi-val" id="kAll">0</div></div>
      <div class="kpi-box" onclick="setCeFilter('urgent')"><div class="kpi-lbl" style="color:#b91c1c;">🚨 פרות דחופות</div><div class="kpi-val" style="color:#b91c1c;" id="kUrgent">0</div></div>
      <div class="kpi-box" onclick="setCeFilter('trim')"><div class="kpi-lbl" style="color:#b45309;">🦶 צריכות טילוף</div><div class="kpi-val" style="color:#b45309;" id="kTrim">0</div></div>
      <div class="kpi-box" onclick="setCeFilter('improving')"><div class="kpi-lbl" style="color:#0284c7;">📉 בשיפור</div><div class="kpi-val" style="color:#0284c7;" id="kImprov">0</div></div>
      <div class="kpi-box" onclick="setCeFilter('healthy')"><div class="kpi-lbl" style="color:#2B4C7E;">✅ בריאות (דחיפות 0)</div><div class="kpi-val" style="color:#2B4C7E;" id="kHealthy">0</div></div>
      <div class="kpi-box"><div class="kpi-lbl">מעקב וטרינר</div><div class="kpi-val" id="kVet">0</div></div>
      <div class="kpi-box"><div class="kpi-lbl">ציון ≥75 (%)</div><div class="kpi-val" id="kGe75">0%</div></div>
      <div class="kpi-box"><div class="kpi-lbl">BCS &lt; 2.0 (%)</div><div class="kpi-val" id="kBcs2">0%</div></div>
    </div>

    <div class="filter-bar no-print">
      <div class="tab-group" id="ceFilterTabs">
        <button class="f-tab active" data-filter="all" onclick="setCeFilter('all')">כל הפרות (<span id="tAll">0</span>)</button>
        <button class="f-tab" data-filter="urgent" onclick="setCeFilter('urgent')">🚨 פרות דחופות (<span id="tUrgent">0</span>)</button>
        <button class="f-tab" data-filter="trim" onclick="setCeFilter('trim')">🦶 צריכות טילוף (<span id="tTrim">0</span>)</button>
        <button class="f-tab" data-filter="improving" onclick="setCeFilter('improving')">📉 בשיפור (<span id="tImprov">0</span>)</button>
        <button class="f-tab" data-filter="healthy" onclick="setCeFilter('healthy')">✅ פרות בריאות (<span id="tHealthy">0</span>)</button>
      </div>
      <input type="text" class="ce-search" id="ceSearch" placeholder="חיפוש מספר פרה / קבוצה / סיבה..." oninput="renderCeTable()">
    </div>

    <div class="tbl-wrap">
      <table id="ceTable">
        <thead>
          <tr>
            <th>#</th>
            <th data-sort-key="urgency_score" onclick="sortCe('urgency_score')">דחיפות</th>
            <th data-sort-key="farm_tag" onclick="sortCe('farm_tag')">פרה</th>
            <th data-sort-key="current_group" onclick="sortCe('current_group')">קבוצה</th>
            <th data-sort-key="mobility_score" onclick="sortCe('mobility_score')">ניידות</th>
            <th data-sort-key="rise_4d" onclick="sortCe('rise_4d')">עלייה 4י׳</th>
            <th data-sort-key="trend_3d" onclick="sortCe('trend_3d')">מגמה 3י׳</th>
            <th data-sort-key="bcs" onclick="sortCe('bcs')">BCS</th>
            <th>גרף מגמה (לחץ להרחבה)</th>
            <th>וידאו אחרון</th>
            <th data-sort-key="observed_date" onclick="sortCe('observed_date')">תאריך</th>
            <th data-sort-key="priority_reason" onclick="sortCe('priority_reason')">סטטוס / סיבה</th>
          </tr>
        </thead>
        <tbody id="ceBody"></tbody>
      </table>
    </div>

    <div id="ceVetWatchWrap" class="sec-sub"></div>
    <div id="ceExcludedWrap" class="sec-sub"></div>
  </article>

  <!-- Expanded Interactive Trend Modal -->
  <div class="modal-backdrop no-print" id="ceTrendModal" onclick="if(event.target===this) closeTrendModal()">
    <div class="modal-card">
      <div class="modal-hdr">
        <div>
          <h2 id="tmTitle" style="margin:0; font-size:18px; color:#1B365D;">מגמת ניידות ו-BCS</h2>
          <div id="tmSub" style="font-size:12.5px; color:#3c4f49;"></div>
        </div>
        <div style="display:flex; gap:6px; flex-wrap:wrap;">
          <button class="btn" id="tmVideoBtn">🎬 צפייה בווידאו האחרון</button>
          <button class="btn primary" id="tmCowBtn">🐮 פתח כרטיס פרה</button>
          <button class="btn" onclick="closeTrendModal()">סגור ✕</button>
        </div>
      </div>
      <div class="modal-body">
        <div class="modal-stats" id="tmStats"></div>
        <div class="chart-wrap">
          <div class="chart-tooltip" id="tmTooltip"></div>
          <svg id="tmSvg" viewBox="0 0 780 300" style="width:100%; height:auto; display:block;"></svg>
        </div>
        <div style="display:flex; flex-wrap:wrap; gap:14px; font-size:12px; color:#475569; margin-top:8px;">
          <span>● <b>קו רציף:</b> ציון ניידות (0–100 · שמאל)</span>
          <span>┈ <b>קו מקווקו סגול:</b> ציון BCS (1.5–4.5 · ימין)</span>
          <span style="color:#2563EB;">■ 0–39 תקין</span>
          <span style="color:#d97706;">■ 40–69 טילוף/מעקב</span>
          <span style="color:#dc2626;">■ 70–100 דחוף</span>
        </div>
      </div>
    </div>
  </div>

  <!-- Cow Card Side Drawer -->
  <div class="rep-backdrop no-print" id="repBackdrop" onclick="closeReportCowCard()"></div>
  <aside class="rep-drawer no-print" id="repCowDrawer" aria-hidden="true">
    <div class="rep-drawer-hdr">
      <h2 id="repCowTitle" style="margin:0; font-size:18px; color:#1B365D;">כרטיס פרה</h2>
      <div style="display:flex; align-items:center; gap:6px;">
        <a class="btn home-btn" style="padding:5px 10px; font-size:13px;" href="__HOME_HREF__">🏠 דף הבית</a>
        <button class="btn" style="padding:5px 10px;" onclick="closeReportCowCard()">סגור ✕</button>
      </div>
    </div>
    <div class="rep-drawer-body" id="repCowBody"></div>
  </aside>

<script>
const CE_DATA = __DATA_JSON__;
const REPORT_FARM_ID = CE_DATA.farm_id;
const CE_STATE = { filter: 'all', sortKey: 'urgency_score', sortDir: 'desc' };
const BY_TAG = {};
(CE_DATA.rows || []).forEach(r => { BY_TAG[String(r.farm_tag)] = r; });

function escHtml(v) {
  return String(v ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
}
function fmtN(v, d = 1) {
  if (v === null || v === undefined || v === '') return '—';
  const n = Number(v);
  return Number.isNaN(n) ? escHtml(v) : n.toLocaleString('he-IL', { maximumFractionDigits: d, minimumFractionDigits: d });
}

function buildSparklineSvg(row) {
  const pts = (row.history || []).filter(p => p.mobility !== null && p.mobility !== undefined).slice(-30);
  const color = row.severity_color || '#2563EB';
  if (!pts.length) return '<span style="color:#94a3b8; font-size:11px;">אין גרף</span>';
  const W = 94, H = 26, pad = 3;
  const coords = pts.map((p, i) => {
    const x = pts.length === 1 ? W / 2 : pad + (i / (pts.length - 1)) * (W - pad * 2);
    const val = Math.max(0, Math.min(100, Number(p.mobility)));
    const y = (H - pad) - (val / 100) * (H - pad * 2);
    return [x.toFixed(1), y.toFixed(1)];
  });
  const poly = coords.map(c => c[0] + ',' + c[1]).join(' ');
  const last = coords[coords.length - 1];
  return `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="display:block;">
    <line x1="0" y1="${((H-pad) - 0.7*(H-pad*2)).toFixed(1)}" x2="${W}" y2="${((H-pad) - 0.7*(H-pad*2)).toFixed(1)}" stroke="#fee2e2" stroke-width="1"/>
    <line x1="0" y1="${((H-pad) - 0.4*(H-pad*2)).toFixed(1)}" x2="${W}" y2="${((H-pad) - 0.4*(H-pad*2)).toFixed(1)}" stroke="#fef3c7" stroke-width="1"/>
    <polyline fill="none" stroke="${escHtml(color)}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" points="${poly}"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="2.8" fill="${escHtml(color)}"/>
  </svg>`;
}

function urgencyBadgeHtml(r) {
  const u = Number(r.urgency_score || 0);
  if (u >= 70) return `<span class="urg-badge urg-high">${u} · דחוף</span>`;
  if (u >= 40) return `<span class="urg-badge urg-med">${u} · לטילוף</span>`;
  return `<span class="urg-badge urg-zero">0 · לא דחוף</span>`;
}

function setCeFilter(f) {
  CE_STATE.filter = f;
  document.querySelectorAll('#ceFilterTabs .f-tab').forEach(b => b.classList.toggle('active', b.dataset.filter === f));
  renderCeTable();
}

function sortCe(key) {
  if (CE_STATE.sortKey === key) {
    CE_STATE.sortDir = CE_STATE.sortDir === 'desc' ? 'asc' : 'desc';
  } else {
    CE_STATE.sortKey = key;
    CE_STATE.sortDir = (key === 'farm_tag' || key === 'current_group') ? 'asc' : 'desc';
  }
  document.querySelectorAll('#ceTable thead th[data-sort-key]').forEach(th => {
    th.classList.remove('sort-asc', 'sort-desc');
    if (th.dataset.sortKey === CE_STATE.sortKey) {
      th.classList.add(CE_STATE.sortDir === 'asc' ? 'sort-asc' : 'sort-desc');
    }
  });
  renderCeTable();
}

function matchesCeFilter(r) {
  const f = CE_STATE.filter;
  if (f === 'urgent') return !!r.is_urgent;
  if (f === 'trim') return !!r.needs_trim;
  if (f === 'improving') return !!r.is_improving;
  if (f === 'healthy') return !!r.is_healthy;
  return true;
}

function _shortCeGroup(g) {
  const s = String(g || '').trim().replace(/\s+/g, ' ');
  if (!s) return '—';
  const mm = s.match(/^חולבות\s*(\d+)$/);
  if (mm) return `ח${mm[1]}`;
  const map = { 'חולבות': 'חול׳', 'יבשות': 'יב׳', 'עגלות הרות': 'עג.הר', 'לול ישן': 'לול', 'פיטום': 'פיט׳', 'יונקים': 'יונק׳', 'יונקים - ישן': 'יונק.י' };
  return map[s] || s;
}

function renderCeTable() {
  const q = (document.getElementById('ceSearch').value || '').trim().toLowerCase();
  const rows = (CE_DATA.rows || []).filter(r => {
    if (!matchesCeFilter(r)) return false;
    if (!q) return true;
    return String(r.farm_tag || '').toLowerCase().includes(q)
      || String(r.current_group || '').toLowerCase().includes(q)
      || String(r.priority_reason || '').toLowerCase().includes(q);
  });

  const key = CE_STATE.sortKey;
  const mult = CE_STATE.sortDir === 'asc' ? 1 : -1;
  rows.sort((a, b) => {
    const va = a[key], vb = b[key];
    if (va === null || va === undefined || va === '') return 1;
    if (vb === null || vb === undefined || vb === '') return -1;
    const na = Number(va), nb = Number(vb);
    if (!Number.isNaN(na) && !Number.isNaN(nb)) return (na - nb) * mult;
    return String(va).localeCompare(String(vb), 'he', { numeric: true }) * mult;
  });

  const tbody = document.getElementById('ceBody');
  if (!rows.length) {
    tbody.innerHTML = '<tr><td colspan="12" style="text-align:center; padding:22px; color:#64748b;">אין פרות התואמות לסינון הנוכחי.</td></tr>';
    return;
  }
  tbody.innerHTML = rows.map((r, idx) => {
    const tag = escHtml(r.farm_tag);
    const r4 = r.rise_4d !== null && r.rise_4d !== undefined ? (r.rise_4d > 0 ? '+' + r.rise_4d : String(r.rise_4d)) : '—';
    const t3 = r.trend_3d !== null && r.trend_3d !== undefined ? (r.trend_3d > 0 ? '+' + r.trend_3d : String(r.trend_3d)) : '—';
    return `<tr>
      <td>${idx + 1}</td>
      <td>${urgencyBadgeHtml(r)}</td>
      <td><a class="tag-pill" href="/?farm=${encodeURIComponent(REPORT_FARM_ID)}&cow=${encodeURIComponent(r.farm_tag)}" onclick="return openReportCowCard(event, '${tag}')">#${tag}</a></td>
      <td title="${escHtml(r.current_group || '')}">${escHtml(_shortCeGroup(r.current_group))}</td>
      <td><b style="color:${escHtml(r.severity_color || '#0f172a')};">${r.mobility_score !== null && r.mobility_score !== undefined ? escHtml(r.mobility_score) : '—'}</b></td>
      <td>${escHtml(r4)}</td>
      <td>${escHtml(t3)}</td>
      <td>${r.bcs !== null && r.bcs !== undefined ? fmtN(r.bcs, 2) : '—'}</td>
      <td><button class="ce-spark-btn" onclick="openTrendModal('${tag}')" title="לחץ לגרף מורחב (${(r.history || []).length} ימים)">${buildSparklineSvg(r)}<span style="font-size:11px;">📈</span></button></td>
      <td><a class="vid-btn" href="#video-${tag}" onclick="return openCeVideo(event, '${tag}', this)">🎬 וידאו</a></td>
      <td>${escHtml(r.observed_date || '—')}</td>
      <td>${escHtml(r.priority_reason || '—')}</td>
    </tr>`;
  }).join('');
}

async function openCeVideo(evt, farmTag, btnEl) {
  if (evt) evt.preventDefault();
  const prev = btnEl ? btnEl.textContent : '';
  if (btnEl) { btnEl.textContent = '⏳ טוען...'; }
  try {
    const resp = await fetch(`/api/farms/${encodeURIComponent(REPORT_FARM_ID)}/animals/${encodeURIComponent(farmTag)}/cattleeye-video`, { credentials: 'same-origin' });
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.detail || ('HTTP ' + resp.status));
    if (data.video_url) {
      window.open(data.video_url, '_blank', 'noopener');
    } else {
      alert('לא נמצא סרטון זמין ב-CattleEye לפרה #' + farmTag);
    }
  } catch (err) {
    alert('שגיאה בפתיחת וידאו CattleEye לפרה #' + farmTag + ': ' + err.message);
  } finally {
    if (btnEl) btnEl.textContent = prev || '🎬 וידאו';
  }
  return false;
}

function closeTrendModal() {
  document.getElementById('ceTrendModal').classList.remove('open');
}

function openTrendModal(farmTag) {
  const r = BY_TAG[String(farmTag)];
  if (!r) return;
  document.getElementById('tmTitle').textContent = `מגמת ניידות ו-BCS — פרה #${r.farm_tag} (${r.current_group || '—'})`;
  document.getElementById('tmSub').textContent = `${r.priority_reason || ''} · עד תאריך ${r.observed_date || '—'}`;
  document.getElementById('tmVideoBtn').onclick = (e) => openCeVideo(e, r.farm_tag, document.getElementById('tmVideoBtn'));
  document.getElementById('tmCowBtn').onclick = () => { closeTrendModal(); openReportCowCard(null, r.farm_tag); };

  document.getElementById('tmStats').innerHTML = `
    <div class="m-stat">דחיפות${urgencyBadgeHtml(r)}</div>
    <div class="m-stat">ניידות אחרונה<b style="color:${escHtml(r.severity_color || '#0f172a')}">${r.mobility_score ?? '—'}</b></div>
    <div class="m-stat">ממוצע 3 ימים<b>${r.avg_3d ?? '—'}</b></div>
    <div class="m-stat">עלייה 4 ימים<b>${r.rise_4d ?? '—'}</b></div>
    <div class="m-stat">BCS אחרון<b>${r.bcs !== null && r.bcs !== undefined ? fmtN(r.bcs, 2) : '—'}</b></div>
    <div class="m-stat">טילוף אחרון בנעה<b>${escHtml(r.last_trim_date || 'לא תועד ב-45י׳')}</b></div>
  `;

  const svg = document.getElementById('tmSvg');
  const tip = document.getElementById('tmTooltip');
  const hist = r.history || [];
  const W = 780, H = 300, ml = 46, mr = 46, mt = 18, mb = 36;
  const cw = W - ml - mr, ch = H - mt - mb;

  if (!hist.length) {
    svg.innerHTML = `<text x="390" y="150" text-anchor="middle" fill="#64748b" font-size="14">אין נקודות מדידה היסטוריות</text>`;
    document.getElementById('ceTrendModal').classList.add('open');
    return;
  }

  const xOf = i => hist.length === 1 ? ml + cw / 2 : ml + (i / (hist.length - 1)) * cw;
  const yMob = v => mt + ch - (Math.max(0, Math.min(100, v)) / 100) * ch;
  const yBcs = v => mt + ch - ((Math.max(1.5, Math.min(4.5, v)) - 1.5) / 3.0) * ch;

  let out = '';
  // Severity zones
  out += `<rect x="${ml}" y="${yMob(100)}" width="${cw}" height="${yMob(70)-yMob(100)}" fill="#fef2f2" opacity="0.75"/>`;
  out += `<rect x="${ml}" y="${yMob(70)}" width="${cw}" height="${yMob(40)-yMob(70)}" fill="#fffbeb" opacity="0.75"/>`;
  out += `<rect x="${ml}" y="${yMob(40)}" width="${cw}" height="${yMob(0)-yMob(40)}" fill="#f0fdf4" opacity="0.7"/>`;

  // Horizontal grid + Left/Right Y labels
  [0, 20, 40, 60, 70, 80, 100].forEach(v => {
    const yy = yMob(v);
    out += `<line x1="${ml}" y1="${yy}" x2="${W-mr}" y2="${yy}" stroke="#e2e8f0" stroke-width="1"/>`;
    out += `<text x="${ml-6}" y="${yy+4}" text-anchor="end" fill="#475569" font-size="11">${v}</text>`;
  });
  [1.5, 2.5, 3.5, 4.5].forEach(bv => {
    const yy = yBcs(bv);
    out += `<text x="${W-mr+6}" y="${yy+4}" text-anchor="start" fill="#7c3aed" font-size="11">${bv.toFixed(1)}</text>`;
  });

  // Last trim marker if inside chart range
  if (r.last_trim_date) {
    const ti = hist.findIndex(p => p.date >= r.last_trim_date);
    if (ti >= 0) {
      const tx = xOf(ti);
      out += `<line x1="${tx}" y1="${mt}" x2="${tx}" y2="${mt+ch}" stroke="#2B4C7E" stroke-width="1.5" stroke-dasharray="4 3"/>`;
      out += `<text x="${tx}" y="${mt+12}" text-anchor="middle" fill="#2B4C7E" font-size="11" font-weight="700">טילוף</text>`;
    }
  }

  // BCS polyline
  const bcsPts = hist.map((p, i) => p.bcs !== null && p.bcs !== undefined ? `${xOf(i).toFixed(1)},${yBcs(p.bcs).toFixed(1)}` : null).filter(Boolean);
  if (bcsPts.length > 1) {
    out += `<polyline fill="none" stroke="#7c3aed" stroke-width="2" stroke-dasharray="5 4" points="${bcsPts.join(' ')}"/>`;
  }

  // Mobility polyline
  const lineCol = r.severity_color || '#1B365D';
  const mobPts = hist.map((p, i) => p.mobility !== null && p.mobility !== undefined ? `${xOf(i).toFixed(1)},${yMob(p.mobility).toFixed(1)}` : null).filter(Boolean);
  if (mobPts.length > 1) {
    out += `<polyline fill="none" stroke="${escHtml(lineCol)}" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" points="${mobPts.join(' ')}"/>`;
  }

  // Interactive points + X labels
  const step = Math.max(1, Math.ceil(hist.length / 7));
  hist.forEach((p, i) => {
    const x = xOf(i);
    if (i % step === 0 || i === hist.length - 1) {
      out += `<text x="${x}" y="${H-12}" text-anchor="middle" fill="#475569" font-size="10.5">${escHtml(p.date.slice(5))}</text>`;
    }
    if (p.mobility !== null && p.mobility !== undefined) {
      const y = yMob(p.mobility);
      const ptCol = p.mobility >= 70 ? '#dc2626' : (p.mobility >= 40 ? '#d97706' : '#2563EB');
      out += `<circle cx="${x}" cy="${y}" r="4" fill="${ptCol}" stroke="#fff" stroke-width="1.2" class="tm-pt" data-idx="${i}" style="cursor:pointer;"/>`;
    }
  });

  svg.innerHTML = out;
  svg.querySelectorAll('.tm-pt').forEach(el => {
    el.addEventListener('mouseenter', () => {
      const p = hist[Number(el.dataset.idx)];
      tip.textContent = `${p.date} | ניידות: ${p.mobility ?? '—'}${p.bcs !== null && p.bcs !== undefined ? ' | BCS: ' + Number(p.bcs).toFixed(2) : ''}`;
      tip.style.display = 'block';
      const rect = svg.getBoundingClientRect();
      const wrapRect = svg.parentElement.getBoundingClientRect();
      const cx = (Number(el.getAttribute('cx')) / W) * rect.width;
      const cy = (Number(el.getAttribute('cy')) / H) * rect.height;
      tip.style.left = Math.max(8, Math.min(wrapRect.width - 210, cx - 80)) + 'px';
      tip.style.top = Math.max(4, cy - 34) + 'px';
    });
    el.addEventListener('mouseleave', () => { tip.style.display = 'none'; });
  });

  document.getElementById('ceTrendModal').classList.add('open');
}

function closeReportCowCard() {
  document.getElementById('repBackdrop')?.classList.remove('open');
  document.getElementById('repCowDrawer')?.classList.remove('open');
}

async function openReportCowCard(evt, farmTag) {
  if (evt && (evt.ctrlKey || evt.metaKey || evt.shiftKey || evt.button === 1)) return true;
  if (evt) evt.preventDefault();
  document.getElementById('repBackdrop').classList.add('open');
  document.getElementById('repCowDrawer').classList.add('open');
  document.getElementById('repCowTitle').textContent = 'כרטיס פרה #' + farmTag;
  const body = document.getElementById('repCowBody');
  body.innerHTML = '<div style="padding:16px; color:#3c4f49;">טוען נתוני פרה...</div>';
  try {
    const resp = await fetch(`/api/farms/${encodeURIComponent(REPORT_FARM_ID)}/animals/${encodeURIComponent(farmTag)}`, { credentials: 'same-origin' });
    if (!resp.ok) throw new Error('שגיאה ' + resp.status);
    const data = await resp.json();
    const c = data.cow || {};
    const s = c.snapshot || {};
    const dashUrl = `/?farm=${encodeURIComponent(REPORT_FARM_ID)}&cow=${encodeURIComponent(farmTag)}`;
    const ce = data.cattleeye_summary || null;
    body.innerHTML = `
      <div style="display:flex; flex-wrap:wrap; gap:8px;">
        <a class="btn primary" href="${dashUrl}">📈 פתח כרטיס מלא</a>
        <a class="btn" href="#vid-${escHtml(farmTag)}" onclick="return openCeVideo(event, '${escHtml(farmTag)}', this)">🎬 וידאו CattleEye</a>
        <button class="btn" onclick="closeReportCowCard(); openTrendModal('${escHtml(farmTag)}')">📊 גרף מורחב</button>
      </div>
      <div class="rep-grid">
        <div class="rep-tile"><div>קבוצה</div><strong>${escHtml(c.current_group || '—')}</strong></div>
        <div class="rep-tile"><div>מספר ממשלתי</div><strong>${escHtml(c.gov_id || '—')}</strong></div>
        <div class="rep-tile"><div>תחלובה / ימי חליבה</div><strong>${escHtml(s.lactation ?? '—')} / ${escHtml(s.days_in_milk ?? '—')}</strong></div>
        <div class="rep-tile"><div>חמ"מ שבוע / חלב יום</div><strong>${c.weekly_ecm !== null ? fmtN(c.weekly_ecm, 1) : '—'} / ${c.last_daily_yield !== null ? fmtN(c.last_daily_yield, 1) : '—'}</strong></div>
        <div class="rep-tile"><div>ניידות CattleEye</div><strong>${ce ? escHtml(ce.latest_mobility) + ' (' + escHtml(ce.latest_date) + ')' : '—'}</strong></div>
        <div class="rep-tile"><div>BCS CattleEye</div><strong>${ce && ce.latest_bcs !== null ? fmtN(ce.latest_bcs, 2) : '—'}</strong></div>
      </div>
    `;
  } catch (err) {
    body.innerHTML = '<div style="padding:16px; color:#b3261e;">שגיאה: ' + escHtml(err.message) + '</div>';
  }
  return false;
}

(function initCePage() {
  const st = CE_DATA.stats || {};
  document.getElementById('ceAsOf').textContent = CE_DATA.as_of_date || '—';
  document.getElementById('kAll').textContent = st.all_count ?? (CE_DATA.rows || []).length;
  document.getElementById('kUrgent').textContent = st.urgent_count ?? 0;
  document.getElementById('kTrim').textContent = st.trim_total_count ?? ((st.urgent_count || 0) + (st.medium_count || 0));
  document.getElementById('kImprov').textContent = st.improving_count ?? 0;
  document.getElementById('kHealthy').textContent = st.healthy_count ?? 0;
  document.getElementById('kVet').textContent = st.vet_watch_count ?? 0;
  document.getElementById('kGe75').textContent = (st.pct_ge_75 ?? 0) + '%';
  document.getElementById('kBcs2').textContent = (st.pct_bcs_lt_2 ?? 0) + '%';

  document.getElementById('tAll').textContent = document.getElementById('kAll').textContent;
  document.getElementById('tUrgent').textContent = document.getElementById('kUrgent').textContent;
  document.getElementById('tTrim').textContent = document.getElementById('kTrim').textContent;
  document.getElementById('tImprov').textContent = document.getElementById('kImprov').textContent;
  document.getElementById('tHealthy').textContent = document.getElementById('kHealthy').textContent;

  const vw = CE_DATA.vet_watch || [];
  if (vw.length) {
    document.getElementById('ceVetWatchWrap').innerHTML = `<h2>🩺 המלצות לבדיקת וטרינר — צליעה כרונית לאחר טילוף (${vw.length})</h2>
      <div class="tbl-wrap"><table><thead><tr><th>#</th><th>פרה</th><th>קבוצה</th><th>ניידות</th><th>ציון בטילוף</th><th>החמרה</th><th>וידאו</th><th>פירוט</th></tr></thead><tbody>
      ${vw.map((v, i) => `<tr><td>${i+1}</td><td><a class="tag-pill" href="#" onclick="return openReportCowCard(event,'${escHtml(v.farm_tag)}')">#${escHtml(v.farm_tag)}</a></td><td>${escHtml(v.current_group)}</td><td><b>${v.mobility_score}</b></td><td>${v.trim_baseline_score}</td><td>+${v.worsened_since_trim}</td><td><a class="vid-btn" href="#" onclick="return openCeVideo(event,'${escHtml(v.farm_tag)}',this)">🎬 וידאו</a></td><td>${escHtml(v.reason)}</td></tr>`).join('')}
      </tbody></table></div>`;
  }

  const ex = CE_DATA.excluded_recent_trims || [];
  if (ex.length) {
    document.getElementById('ceExcludedWrap').innerHTML = `<h2>🩹 טופלו/טולפו ב-10 הימים האחרונים בנעה (${ex.length})</h2>
      <div class="tbl-wrap"><table><thead><tr><th>#</th><th>פרה</th><th>קבוצה</th><th>ניידות</th><th>וידאו</th><th>תאריך טיפול</th><th>פירוט</th></tr></thead><tbody>
      ${ex.map((x, i) => `<tr><td>${i+1}</td><td><a class="tag-pill" href="#" onclick="return openReportCowCard(event,'${escHtml(x.farm_tag)}')">#${escHtml(x.farm_tag)}</a></td><td>${escHtml(x.current_group)}</td><td>${x.mobility_score}</td><td><a class="vid-btn" href="#" onclick="return openCeVideo(event,'${escHtml(x.farm_tag)}',this)">🎬 וידאו</a></td><td>${escHtml(x.last_trim_date || '—')}</td><td>${escHtml(x.reason)}</td></tr>`).join('')}
      </tbody></table></div>`;
  }

  document.querySelector('#ceTable thead th[data-sort-key="urgency_score"]')?.classList.add('sort-desc');
  renderCeTable();
})();
</script>
</body>
</html>"""
    return (
        tpl.replace("__TITLE__", html.escape(title))
        .replace("__SUBTITLE__", html.escape(subtitle))
        .replace("__SUMMARY__", html.escape(summary))
        .replace("__HOME_HREF__", home_href)
        .replace("__BASE_DL__", base_dl)
        .replace("__FARM_ID__", html.escape(farm_id))
        .replace("__VERSION__", html.escape(BAKAI_VERSION_DISPLAY))
        .replace("__DATA_JSON__", payload_json)
    )

