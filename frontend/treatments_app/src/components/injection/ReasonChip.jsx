import React from "react";
import { Stethoscope } from "lucide-react";
import { useLang } from "@/lib/LanguageContext";
import { translateDiagnosis, translateLeg } from "@/lib/diagnosisTranslations";

// Small chip with the treatment reason in words ("צליעה א\"י") — the Noa
// diagnosis code is not shown. Imported (excel) treatments carry no reason,
// so nothing is rendered for them.
export default function ReasonChip({ task, dark = false }) {
  const { lang } = useLang();
  const rawName = task?.reason_noa_name || task?.reason;
  if (!rawName) return null;
  const name = translateDiagnosis(rawName, lang);
  const legTxt = task?.reason_leg && task.reason_leg !== "כללי" ? translateLeg(task.reason_leg, lang) : "";
  const leg = legTxt ? ` · ${legTxt}` : "";
  const note = task?.reason_note ? ` (${task.reason_note})` : "";
  return (
    <span
      title={`${name}${leg}${note}`}
      className="shrink-0 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border"
      style={
        dark
          ? { backgroundColor: "rgba(255,255,255,0.18)", borderColor: "rgba(255,255,255,0.5)" }
          : { backgroundColor: "#eef2ff", borderColor: "#c7d2fe" }
      }
    >
      <Stethoscope
        className="w-3 h-3 shrink-0"
        style={{ color: dark ? "#ffffff" : "#4338ca" }}
        strokeWidth={2.5}
      />
      <span
        className="text-[0.6875rem] font-bold leading-none whitespace-nowrap"
        style={{ color: dark ? "#ffffff" : "#3730a3" }}
      >
        {name}{leg}
      </span>
    </span>
  );
}