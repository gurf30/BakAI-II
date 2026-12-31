import React, { useMemo } from "react";
import { Check, Milk, MilkOff, Stethoscope } from "lucide-react";
import TrilingualText from "./TrilingualText";
import { T, translateTreatmentType, isRtlLang } from "@/lib/injectionTranslations";
import { translateDiagnosis, translateLeg } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";
import { groupCowTreatments, fmtDate, fmtRange } from "@/lib/cowTreatments";

// All treatment courses of one cow — shown inside the cow's info popup.
export default function CowTreatmentsList({ tasks, currentTaskId }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const groups = useMemo(
    () => groupCowTreatments(tasks, currentTaskId),
    [tasks, currentTaskId]
  );

  if (!tasks) return null;

  return (
    <div className="mt-3" dir={rtl ? "rtl" : "ltr"}>
      <div className="flex items-center justify-between gap-2 mb-1.5">
        <span className="text-[0.6875rem] font-bold" style={{ color: "#334155" }}>
          <TrilingualText t={T.cowTreatments} />
        </span>
        <span
          className="shrink-0 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold"
          style={{ backgroundColor: "#EFF4FA", color: "#1B365D" }}
        >
          {groups.length}
        </span>
      </div>

      {groups.length === 0 ? (
        <p className="text-[0.6875rem]" style={{ color: "#64748b" }}>
          <TrilingualText t={T.noTreatments} />
        </p>
      ) : (
        <div className="space-y-1.5">
          {groups.map((g) => (
            <div
              key={g.key}
              className="rounded-lg border-2 px-2 py-1.5"
              style={{
                borderColor: g.isCurrent ? "#2563EB" : "#e2e8f0",
                backgroundColor: g.isCurrent ? "#EFF4FA" : "#ffffff",
              }}
            >
              <div className="flex items-center justify-between gap-1.5">
                <span
                  className="text-[0.8125rem] font-bold truncate"
                  style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
                >
                  {g.drug}
                </span>
                <span
                  className="shrink-0 flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.625rem] font-bold"
                  style={{ backgroundColor: "#E7EEF6", color: "#1B365D", border: "1px solid #B6C7DE" }}
                >
                  <Check className="w-3 h-3 shrink-0" strokeWidth={3} />
                  {g.done}/{g.total}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-1 mt-1">
                {g.isCurrent && (
                  <span
                    className="rounded-full px-2 py-0.5 text-[0.625rem] font-bold"
                    style={{ backgroundColor: "#2563EB", color: "#ffffff" }}
                  >
                    <TrilingualText t={T.currentTreatment} />
                  </span>
                )}
                <span
                  className="rounded-full px-2 py-0.5 text-[0.625rem] font-bold"
                  style={{ backgroundColor: "#EFF4FA", color: "#1B365D" }}
                >
                  {translateTreatmentType(g.treatment_type, lang)}
                </span>
                {g.reason && (
                  <span
                    className="inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[0.625rem] font-bold"
                    style={{ backgroundColor: "#eef2ff", borderColor: "#c7d2fe", color: "#3730a3" }}
                  >
                    <Stethoscope className="w-2.5 h-2.5 shrink-0" strokeWidth={2.5} />
                    {translateDiagnosis(g.reason, lang)}{g.reason_leg ? ` · ${translateLeg(g.reason_leg, lang)}` : ""}{g.reason_note ? ` (${g.reason_note})` : ""}
                  </span>
                )}
                {g.start_date && (
                  <span className="text-[0.625rem] font-semibold" style={{ color: "#475569" }}>
                    <span dir="ltr">{fmtRange(g.start_date, g.end_date)}</span>
                  </span>
                )}
              </div>

              {(g.milk_discard_until || g.milk_ok_date) && (
                <div className="flex flex-wrap items-center gap-1 mt-1">
                  {g.milk_discard_until && (
                    <span
                      className="flex items-center gap-1 rounded-full border px-2 py-0.5 text-[0.625rem] font-bold"
                      style={{ backgroundColor: "#fee2e2", borderColor: "#fca5a5", color: "#b91c1c" }}
                    >
                      <MilkOff className="w-3 h-3 shrink-0" strokeWidth={2.5} />
                      <TrilingualText t={T.milkDiscardUntil} /> {fmtDate(g.milk_discard_until)}
                    </span>
                  )}
                  {g.milk_ok_date && (
                    <span
                      className="flex items-center gap-1 rounded-full border px-2 py-0.5 text-[0.625rem] font-bold"
                      style={{ backgroundColor: "#ECF7F0", borderColor: "#BAE0C8", color: "#1E5D38" }}
                    >
                      <Milk className="w-3 h-3 shrink-0" strokeWidth={2.5} />
                      <TrilingualText t={T.milkOkDate} /> {fmtDate(g.milk_ok_date)}
                    </span>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}