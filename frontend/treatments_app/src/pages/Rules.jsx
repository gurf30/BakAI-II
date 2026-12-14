import React from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, ArrowLeft } from "lucide-react";
import TrilingualText from "@/components/injection/TrilingualText";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

// Read-only "Injection rules" page. Until the first metric is defined for this
// app it only shows the empty state — no save or reset buttons.
export default function Rules() {
  const { lang } = useLang();
  const navigate = useNavigate();
  const BackIcon = isRtlLang(lang) ? ArrowRight : ArrowLeft;

  return (
    <div dir={isRtlLang(lang) ? "rtl" : "ltr"} className="p-2 space-y-3">
      <button
        type="button"
        onClick={() => navigate("/")}
        className="flex items-center gap-1.5 text-sm font-semibold px-3 py-2 rounded-lg active:bg-emerald-50 transition-colors"
        style={{ color: "#065f46" }}
      >
        <BackIcon className="w-4 h-4" />
        <TrilingualText t={T.back} />
      </button>

      <div className="flex gap-3 bg-white rounded-xl shadow-sm border border-slate-100 px-3 py-4">
        <span
          className="w-1.5 self-stretch rounded-full shrink-0"
          style={{ background: "#10b981" }}
        />
        <div className="flex flex-col gap-1 min-w-0">
          <h2
            className="text-base font-bold leading-tight"
            style={{ color: "#065f46" }}
          >
            <TrilingualText t={T.rulesPageTitle} />
          </h2>
          <p className="text-sm" style={{ color: "#6b7280" }}>
            <TrilingualText t={T.rulesEmpty} />
          </p>
        </div>
      </div>

      <div className="rounded-xl px-4 py-3" style={{ background: "#d1fae5" }}>
        <div className="text-xs mb-0.5" style={{ color: "#047857" }}>
          <TrilingualText t={T.rulesSummaryTitle} />
        </div>
        <div
          className="text-sm font-bold"
          style={{ color: "#065f46" }}
        >
          <TrilingualText t={T.rulesSummaryEmpty} />
        </div>
      </div>
    </div>
  );
}