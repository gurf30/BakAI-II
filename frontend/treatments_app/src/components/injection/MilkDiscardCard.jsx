import React from "react";
import { MilkOff } from "lucide-react";
import TrilingualText from "./TrilingualText";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

const fmtDate = (d) => {
  const s = d ? String(d).slice(0, 10) : "";
  return s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : "";
};

// Derived milk-discard row: built from the cow's treatment rows, so it has no
// checkbox (nothing to save) — the treatment card keeps the tick itself.
export default function MilkDiscardCard({ task }) {
  const { lang } = useLang();

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="relative overflow-hidden p-1 pr-2.5 rounded-lg border-2"
      style={{ borderColor: "#cbd5e1", backgroundColor: "#ffffff" }}
    >
      <span
        aria-hidden="true"
        className="absolute inset-y-0 right-0 w-1.5"
        style={{ backgroundColor: "#c62828" }}
      />
      <div className="flex items-center gap-2 min-w-0">
        <span
          className="shrink-0 text-[1.1875rem] font-bold leading-none"
          style={{ color: "#004d40", fontFamily: "var(--font-heading)" }}
        >
          {task.cow_number}
        </span>
        {task.drug && (
          <span
            className="min-w-0 inline-flex items-center rounded-md px-1.5 py-0.5 text-[0.8125rem] font-bold leading-tight break-words"
            style={{ backgroundColor: "#e0f2f1", color: "#004d40", fontFamily: "var(--font-heading)" }}
          >
            {task.drug}
          </span>
        )}
        <span
          title="שפיכת חלב / เทนมทิ้ง / പാൽ ഒഴിക്കുക"
          className="ms-auto shrink-0 flex items-center gap-1 rounded-lg px-1.5 py-0.5 border"
          style={{ backgroundColor: "#fef2f2", borderColor: "#fca5a5" }}
        >
          <MilkOff className="w-4 h-4 shrink-0" style={{ color: "#dc2626" }} strokeWidth={2.5} />
          <span className="text-[0.5rem] font-bold leading-[1.4] text-right" style={{ color: "#b91c1c" }}>
            <TrilingualText stack t={T.milkDiscard} />
          </span>
        </span>
      </div>

      <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.6875rem] font-bold">
        <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border" style={{ backgroundColor: "#fef2f2", borderColor: "#fca5a5", color: "#b91c1c" }}>
          <TrilingualText t={T.milkDiscardUntil} />
          <span dir="ltr" className="whitespace-nowrap">
            {fmtDate(task.milk_discard_until)}
          </span>
        </span>
        {task.milk_ok_date && (
          <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border" style={{ backgroundColor: "#ecfdf5", borderColor: "#6ee7b7", color: "#065f46" }}>
            <TrilingualText t={T.milkOkDate} />
            <span dir="ltr" className="whitespace-nowrap">
              {fmtDate(task.milk_ok_date)}
            </span>
          </span>
        )}
      </div>
    </div>
  );
}