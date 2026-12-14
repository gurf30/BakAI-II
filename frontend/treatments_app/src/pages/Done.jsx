import React, { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { CalendarCheck, ChevronLeft, ChevronRight } from "lucide-react";
import moment from "moment";
import { useLang } from "@/lib/LanguageContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { farmData } from "@/lib/farmData";

// "בוצעו" tab — the history of completed injections, as a list of dates.
export default function Done() {
  const { lang } = useLang();
  const navigate = useNavigate();
  const rtl = isRtlLang(lang);
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const Arrow = rtl ? ChevronLeft : ChevronRight;

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await farmData.aggregate(
          "InjectionTask",
          { done: true },
          "injection_date",
          "count"
        );
        if (alive) setRows(res.rows);
      } catch (e) {
        console.error("Failed to load done history", e);
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div dir={rtl ? "rtl" : "ltr"} className="p-2 space-y-2">
      <h2
        className="font-bold text-sm px-1"
        style={{ color: "#064e3b", fontFamily: "var(--font-heading)" }}
      >
        {T.doneHistoryTitle[lang] || T.doneHistoryTitle.he}
      </h2>

      {loading ? (
        <div className="flex justify-center py-8">
          <div className="w-8 h-8 border-4 border-slate-200 border-t-emerald-600 rounded-full animate-spin" />
        </div>
      ) : rows.length === 0 ? (
        <div className="text-center py-10 text-sm font-medium" style={{ color: "#475569" }}>
          {T.noDone[lang] || T.noDone.he}
        </div>
      ) : (
        rows.map((r) => (
          <button
            key={r.injection_date}
            type="button"
            onClick={() => navigate(`/done/${r.injection_date}`)}
            className="w-full flex items-center justify-between gap-2 rounded-lg border-2 px-3 py-2.5 transition active:scale-[0.99]"
            style={{ borderColor: "#cbd5e1", backgroundColor: "#ffffff" }}
          >
            <span className="flex items-center gap-2 min-w-0">
              <CalendarCheck className="w-4 h-4 shrink-0" style={{ color: "#10b981" }} />
              <span
                className="text-[0.9375rem] font-bold"
                style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
              >
                {moment(r.injection_date).format("DD/MM/YYYY")}
              </span>
            </span>
            <span className="flex items-center gap-1.5 shrink-0">
              <span
                className="rounded-md px-1.5 py-0.5 text-[0.6875rem] font-bold"
                style={{ backgroundColor: "#e0f2f1", color: "#004d40" }}
              >
                {r.count} {T.injectionsUnit[lang] || T.injectionsUnit.he}
              </span>
              <Arrow className="w-4 h-4" style={{ color: "#047857" }} />
            </span>
          </button>
        ))
      )}
    </div>
  );
}