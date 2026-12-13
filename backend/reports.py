from __future__ import annotations

import csv
import html
import io
import json
import re
import zipfile
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from backend.auth import get_core_conn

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
                    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
                );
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
) -> dict[str, Any]:
    conn = get_core_conn()
    try:
        ensure_reports_schema(conn)
        clean_sections = sections or []
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO generated_reports (farm_id, title, subtitle, summary, sections)
                VALUES (%s, %s, %s, %s, %s::jsonb)
                RETURNING report_id::text AS report_id, farm_id, title, subtitle, summary, sections, created_at
                """,
                (farm_id, (title or "דוח בקאי").strip(), (subtitle or "").strip(), (summary or "").strip(), json.dumps(clean_sections, ensure_ascii=False)),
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
                       r.sections, r.created_at, COALESCE(f.farm_name, 'משק ' || r.farm_id) AS farm_name
                FROM generated_reports r
                LEFT JOIN farms f ON f.farm_id = r.farm_id
                WHERE r.report_id = %s::uuid AND r.farm_id = %s
                """,
                (report_id, farm_id),
            )
            row = cur.fetchone()
            return dict(row) if row else None
    finally:
        conn.close()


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
                    cells.append(
                        f"<td>{_inline_html(c, farm_id=farm_id, interactive=interactive, is_cow_col=(idx in cow_cols))}</td>"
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
        base_dl = f"/api/farms/{html.escape(farm_id)}/reports/{html.escape(report_id)}/download"
        toolbar = f"""
        <div class="toolbar no-print">
          <a class="btn home-btn" href="{home_href}">🏠 דף הבית (חזרה לדף הפתיחה)</a>
          <button class="btn primary" onclick="window.print()">🖨️ הדפס / שמור כ-PDF</button>
          <a class="btn" href="{base_dl}?format=docx">📄 הורד Word (.docx)</a>
          <a class="btn" href="{base_dl}?format=html">🌐 הורד HTML</a>
          <a class="btn" href="{base_dl}?format=csv">📊 הורד Excel (CSV)</a>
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
            <h2 id="repCowTitle" style="margin:0; font-size:18px; color:#004d40;">כרטיס פרה</h2>
            <div style="display:flex; align-items:center; gap:6px;">
              <a class="btn home-btn" style="padding:5px 10px; font-size:13px;" href="{home_href}">🏠 דף הבית</a>
              <button class="btn" style="padding:5px 10px;" onclick="closeReportCowCard()">סגור ✕</button>
            </div>
          </div>
          <div class="rep-drawer-body" id="repCowBody">
            <div style="color:#3c4f49;">בחר מספר פרה מהדוח.</div>
          </div>
        </aside>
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
                  <h3 style="margin:6px 0; font-size:14px; color:#004d40;">סיכום תחלובות (חלב וחמ"מ)</h3>
                  <div class="tbl-wrap"><table style="font-size:12px;">
                    <thead><tr><th>תח׳</th><th>ימים</th><th style="color:#1d4ed8">ממוצע חלב</th><th style="color:#8b4513">ממוצע חמ"מ</th><th>שומן%</th><th>חלבון%</th></tr></thead>
                    <tbody>${{lac.map(l => `<tr><td><b>${{escHtml(l.lactation)}}</b></td><td>${{escHtml(l.days_recorded)}}</td><td style="color:#1d4ed8">${{fmtN(l.avg_milk, 1)}}</td><td style="color:#8b4513">${{l.avg_ecm !== null ? fmtN(l.avg_ecm, 1) : '—'}}</td><td>${{l.avg_fat_pct !== null ? fmtN(l.avg_fat_pct, 2) + '%' : '—'}}</td><td>${{l.avg_protein_pct !== null ? fmtN(l.avg_protein_pct, 2) + '%' : '—'}}</td></tr>`).join('')}}</tbody>
                  </table></div>
                </div>` : ''}}
              <div>
                <div style="display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:6px; margin:6px 0;">
                  <h3 style="margin:0; font-size:14px; color:#004d40;">אירועי ממשק ובריאות (${{evs.length}})</h3>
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
        function filterRepCowEvents(grp) {{
          const list = window.__repCowEvents || [];
          document.querySelectorAll('#repEvTabs button[data-rep-grp]').forEach(b => {{
            b.classList.toggle('primary', b.dataset.repGrp === grp);
          }});
          const filtered = grp === 'all' ? list : list.filter(ev => (ev.event_groups || ['health']).includes(grp));
          const host = document.getElementById('repCowEventsList');
          if (!host) return;
          host.innerHTML = filtered.slice(0, 30).map(ev => {{
            const f = (ev.payload && ev.payload.fields) || ev.payload || {{}};
            const det = [f['אבחנה'], f['טיפול'], f['תרופה'], f['תאור הארוע']].filter(Boolean).join(' · ') || ev.event_category;
            const gtags = (ev.event_groups || ['health']).map(g => g === 'gynecology' ? 'גניקולוגי' : 'בריאות').join(' · ');
            return `<div style="border:1px solid #dfe6e3; border-radius:8px; padding:7px 10px; background:#fbfdfc; font-size:12px;"><div><b>${{escHtml(ev.date)}}</b> · ${{escHtml(ev.event_category)}} <span style="color:#0b7a63; font-size:11px;">(${{escHtml(gtags)}})</span></div><div style="color:#3c4f49;">${{escHtml(det)}}</div></div>`;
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
<meta name="theme-color" content="#004D40">
<link rel="icon" type="image/png" href="/logo-512.png">
<link rel="apple-touch-icon" href="/logo-512.png">
<title>{html.escape(title)} | {html.escape(farm_name)}</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Heebo:wght@300;400;600;800&display=swap" rel="stylesheet">
<style>
  @page {{ size: A4; margin: 14mm; }}
  * {{ box-sizing: border-box; }}
  body {{
    font-family: "Heebo", system-ui, -apple-system, "Segoe UI", Arial, sans-serif;
    background: radial-gradient(1200px 600px at 100% -10%, #e3efe9 0%, transparent 60%), #f4f7f5;
    color: #0f1b18;
    margin: 0;
    padding: 24px 16px;
    direction: rtl;
  }}
  .page {{
    max-width: 960px;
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
    color: #004D40;
    font-family: inherit;
    font-size: 14px;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
  }}
  .btn:hover {{ background: #E0F2F1; border-color: #80cbc4; }}
  .btn.primary {{ background: #004D40; color: #ffffff; border-color: #004D40; }}
  .btn.primary:hover {{ background: #00695c; border-color: #00695c; }}
  .btn.home-btn {{ background: #e3efe9; color: #004D40; border-color: #80cbc4; font-weight: 700; }}
  .btn.home-btn:hover {{ background: #cde4da; border-color: #004D40; }}
  .footer-nav {{ max-width: 960px; margin: 14px auto 0 auto; display: flex; justify-content: flex-start; gap: 10px; }}
  .hdr {{
    border-bottom: 2px solid #004D40;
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
    gap: 12px;
  }}
  .bakai-logo {{
    width: 48px;
    height: 48px;
    border-radius: 50%;
    background: #ffffff;
    border: 1px solid #E0F2F1;
    overflow: hidden;
    color: #004D40;
    display: grid;
    place-items: center;
    font-weight: 800;
    font-size: 18px;
    flex: 0 0 auto;
  }}
  .bakai-logo img {{ width: 100%; height: 100%; object-fit: contain; display: block; }}
  .hdr h1 {{ margin: 0; font-size: 22px; font-weight: 800; color: #004D40; }}
  .hdr .sub {{ color: #3c4f49; font-size: 14px; margin-top: 4px; }}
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
  .sec h2 {{ font-size: 16px; font-weight: 800; margin: 0 0 10px 0; color: #004d40; border-bottom: 1px solid #dfe6e3; padding-bottom: 6px; }}
  .kpi-row {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 12px; }}
  .kpi-box {{ background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 12px; padding: 10px 12px; }}
  .kpi-lbl {{ font-size: 12px; color: #3c4f49; }}
  .kpi-val {{ font-size: 18px; font-weight: 800; margin-top: 3px; font-variant-numeric: tabular-nums; color: #004d40; }}
  p {{ margin: 6px 0; line-height: 1.65; font-size: 14px; }}
  ul {{ margin: 6px 0; padding-right: 20px; line-height: 1.65; font-size: 14px; }}
  .tbl-wrap {{ overflow-x: auto; margin-top: 8px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; text-align: right; font-variant-numeric: tabular-nums; }}
  th, td {{ border: 1px solid #dfe6e3; padding: 8px 9px; }}
  th {{ background: #eef4f1; color: #004d40; font-weight: 700; white-space: normal; line-height: 1.25; cursor: pointer; user-select: none; }}
  th:hover {{ background: #dfeae5; }}
  th.sort-asc::after {{ content: " ▲"; font-size: 10px; }}
  th.sort-desc::after {{ content: " ▼"; font-size: 10px; }}
  tbody tr:nth-child(even) {{ background: #fbfdfc; }}
  .tag-pill {{ display: inline-block; background: #E0F2F1; color: #004D40; border: 1px solid #80cbc4; border-radius: 999px; padding: 1px 8px; font-weight: 700; text-decoration: none; cursor: pointer; }}
  a.tag-pill:hover {{ background: #b2dfdb; color: #004D40; border-color: #004D40; }}
  .rep-backdrop {{ position: fixed; inset: 0; background: rgba(15, 27, 24, 0.35); z-index: 60; display: none; }}
  .rep-backdrop.open {{ display: block; }}
  .rep-drawer {{ position: fixed; top: 0; left: 0; bottom: 0; width: min(560px, 100vw); background: #ffffff; border-right: 1px solid #dfe6e3; box-shadow: 8px 0 32px rgba(15, 27, 24, 0.16); z-index: 70; display: flex; flex-direction: column; transform: translateX(-100%); transition: transform 0.18s ease-out; }}
  .rep-drawer.open {{ transform: translateX(0); }}
  .rep-drawer-hdr {{ padding: 14px 18px; background: linear-gradient(135deg, #eef4f1 0%, #e3efe9 100%); border-bottom: 1px solid #dfe6e3; display: flex; align-items: center; justify-content: space-between; gap: 10px; }}
  .rep-drawer-body {{ flex: 1; overflow-y: auto; padding: 16px 18px; display: flex; flex-direction: column; gap: 12px; }}
  .rep-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 8px; }}
  .rep-tile {{ background: #fbfdfc; border: 1px solid #dfe6e3; border-radius: 10px; padding: 8px 10px; font-size: 12px; color: #3c4f49; }}
  .rep-tile strong {{ display: block; font-size: 15px; color: #0f1b18; margin-top: 2px; }}
  @media print {{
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
      </div>
    </header>
    {f'<div class="summary">{_inline_html(summary, farm_id=farm_id, interactive=(not standalone_download))}</div>' if summary else ''}
    {''.join(sec_html)}
  </article>
  {footer_nav}
  {cow_drawer_html}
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
