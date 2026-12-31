import React from "react";
import { Stethoscope } from "lucide-react";
import { CS } from "@/lib/cowSummaryTranslations";
import { fmtDate } from "@/lib/cowTreatments";
import { T, translateTreatmentType } from "@/lib/injectionTranslations";
import { translateDiagnosis } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";

function Line({ label, value }) {
  if (!value) return null;
  return (
    <p className="text-[0.75rem] leading-snug" style={{ color: "#334155" }}>
      <span className="font-bold">{label}: </span>
      {value}
    </p>
  );
}

// Latest diagnosis highlighted, with the few before it listed underneath.
export default function CowDiagnosisList({ diagnoses }) {
  const { lang } = useLang();
  const [latest, ...older] = diagnoses;

  if (!latest) {
    return (
      <p className="text-[0.75rem]" style={{ color: "#64748b" }}>
        {CS.noDiagnosis[lang] || CS.noDiagnosis.he}
      </p>
    );
  }

  return (
    <div>
      <div
        className="rounded-lg border-2 px-2.5 py-2"
        style={{ borderColor: "#f59e0b", backgroundColor: "#fffbeb" }}
      >
        <div className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1 text-[0.6875rem] font-bold" style={{ color: "#92400e" }}>
            <Stethoscope className="w-4 h-4 shrink-0" strokeWidth={2.5} />
            {CS.lastDiagnosis[lang] || CS.lastDiagnosis.he}
          </span>
          <span className="text-[0.6875rem] font-bold" style={{ color: "#92400e" }} dir="ltr">
            {fmtDate(latest.date)}
          </span>
        </div>
        <p className="text-[1.0625rem] font-bold leading-tight mt-1" style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}>
          {translateDiagnosis(latest.diagnosis, lang)}
        </p>
        <div className="mt-1 space-y-0.5">
          <Line label={CS.treatment[lang] || CS.treatment.he} value={translateDiagnosis(latest.treatment, lang)} />
          <Line label={T.drug[lang] || T.drug.he} value={latest.drug} />
          <Line label={CS.notes[lang] || CS.notes.he} value={latest.notes} />
        </div>
      </div>

      {older.length > 0 && (
        <div className="mt-2">
          <div className="text-[0.6875rem] font-bold mb-1" style={{ color: "#334155" }}>
            {CS.previousDiagnoses[lang] || CS.previousDiagnoses.he}
          </div>
          <div className="space-y-1">
            {older.map((d) => (
              <div
                key={`${d.date}|${d.diagnosis}`}
                className="flex items-center justify-between gap-2 rounded-lg border px-2 py-1"
                style={{ borderColor: "#e2e8f0", backgroundColor: "#f8fafc" }}
              >
                <span className="text-[0.75rem] font-bold truncate" style={{ color: "#0f172a" }}>
                  {translateDiagnosis(d.diagnosis, lang)}
                </span>
                <span className="shrink-0 text-[0.625rem] font-semibold" style={{ color: "#475569" }} dir="ltr">
                  {fmtDate(d.date)}
                </span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}