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
        className="flex items-center gap-1.5 text-sm font-semibold px-3 py-2 rounded-lg active:bg-[#EFF4FA] transition-colors"
        style={{ color: "#2B4C7E" }}
      >
        <BackIcon className="w-4 h-4" />
        <TrilingualText t={T.back} />
      </button>

      <div className="flex gap-3 bg-white rounded-xl shadow-sm border border-slate-100 px-3 py-4">
        <span
          className="w-1.5 self-stretch rounded-full shrink-0"
          style={{ background: "#2563EB" }}
        />
        <div className="flex flex-col gap-1 min-w-0">
          <h2
            className="text-base font-bold leading-tight"
            style={{ color: "#2B4C7E" }}
          >
            <TrilingualText t={T.rulesPageTitle} />
          </h2>
          <p className="text-sm" style={{ color: "#6b7280" }}>
            <TrilingualText t={T.rulesEmpty} />
          </p>
        </div>
      </div>

      <div className="rounded-xl px-4 py-3" style={{ background: "#E7EEF6" }}>
        <div className="text-xs mb-0.5" style={{ color: "#2B4C7E" }}>
          <TrilingualText t={T.rulesSummaryTitle} />
        </div>
        <div
          className="text-sm font-bold"
          style={{ color: "#2B4C7E" }}
        >
          <TrilingualText t={T.rulesSummaryEmpty} />
        </div>
      </div>
    </div>
  );
}