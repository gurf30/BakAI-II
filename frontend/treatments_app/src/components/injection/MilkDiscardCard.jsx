import React, { useState } from "react";
import { Info, MilkOff, X, Stethoscope } from "lucide-react";
import TrilingualText from "./TrilingualText";
import ReasonChip from "./ReasonChip";
import TreatmentDetailsDialog from "./TreatmentDetailsDialog";
import CowInfoDialog from "./CowInfoDialog";
import { Dialog, DialogContent, DialogClose, DialogTitle } from "@/components/ui/dialog";
import { T, translateTreatmentType, isRtlLang } from "@/lib/injectionTranslations";
import { translateDiagnosis } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";

const fmtDate = (d) => {
  const s = d ? String(d).slice(0, 10) : "";
  return s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : "";
};

// Derived milk-discard row: built from the cow's treatment rows, so it has no
// checkbox (nothing to save) — the (i) button opens the original treatment(s).
export default function MilkDiscardCard({ task, onDeleted }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const sources = Array.isArray(task.sourceTasks) ? task.sourceTasks : [];
  const [selectedSource, setSelectedSource] = useState(null);
  const [listOpen, setListOpen] = useState(false);
  const [cowOpen, setCowOpen] = useState(false);

  const openOriginalInfo = () => {
    if (sources.length === 1) {
      setSelectedSource(sources[0]);
    } else if (sources.length > 1) {
      setListOpen(true);
    } else {
      setCowOpen(true);
    }
  };

  return (
    <div
      dir={rtl ? "rtl" : "ltr"}
      className="relative overflow-hidden p-1 pr-2.5 rounded-lg border-2"
      style={{ borderColor: "#cbd5e1", backgroundColor: "#ffffff" }}
    >
      <span
        aria-hidden="true"
        className="absolute inset-y-0 right-0 w-1.5"
        style={{ backgroundColor: "#c62828" }}
      />
      <div className="flex items-center gap-2 min-w-0">
        <button
          type="button"
          onClick={() => setCowOpen(true)}
          aria-label={task.cow_number}
          className="shrink-0 text-[1.1875rem] font-bold leading-none underline decoration-dotted underline-offset-2 active:scale-95 transition"
          style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}
        >
          {task.cow_number}
        </button>
        {task.drug && (
          <span
            className="min-w-0 inline-flex items-center rounded-md px-1.5 py-0.5 text-[0.8125rem] font-bold leading-tight break-words"
            style={{ backgroundColor: "#EFF4FA", color: "#1B365D", fontFamily: "var(--font-heading)" }}
          >
            {task.drug}
          </span>
        )}
        {sources[0] && <ReasonChip task={sources[0]} />}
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

      <div className="mt-1 flex items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.6875rem] font-bold">
          <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border" style={{ backgroundColor: "#fef2f2", borderColor: "#fca5a5", color: "#b91c1c" }}>
            <TrilingualText t={T.milkDiscardUntil} />
            <span dir="ltr" className="whitespace-nowrap">
              {fmtDate(task.milk_discard_until)}
            </span>
          </span>
          {task.milk_ok_date && (
            <span className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border" style={{ backgroundColor: "#EFF4FA", borderColor: "#93C5FD", color: "#2B4C7E" }}>
              <TrilingualText t={T.milkOkDate} />
              <span dir="ltr" className="whitespace-nowrap">
                {fmtDate(task.milk_ok_date)}
              </span>
            </span>
          )}
        </div>

        <button
          type="button"
          onClick={openOriginalInfo}
          aria-label="הצג הזנת טיפול מקורית"
          title="הצג הזנת טיפול מקורית"
          className="shrink-0 rounded-full border-2 flex items-center justify-center transition active:scale-95"
          style={{
            width: 28,
            height: 28,
            backgroundColor: "#f0fdf4",
            borderColor: "#2563EB",
            color: "#2B4C7E",
          }}
        >
          <Info className="w-4 h-4" strokeWidth={2.5} />
        </button>
      </div>

      <Dialog open={listOpen} onOpenChange={setListOpen}>
        <DialogContent dir={rtl ? "rtl" : "ltr"} className="max-w-[92vw] sm:max-w-sm max-h-[85vh] overflow-y-auto p-3 gap-2 [&>button.opacity-70]:hidden">
          <DialogClose
            aria-label="סגור"
            className="absolute top-2 left-2 rounded-full border flex items-center justify-center transition active:scale-95"
            style={{ width: 40, height: 40, backgroundColor: "#ffffff", borderColor: "#cbd5e1", color: "#334155" }}
          >
            <X className="w-5 h-5" strokeWidth={2.5} />
          </DialogClose>
          <DialogTitle className="text-base font-bold pr-12" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
            פרה {task.cow_number} — טיפולים מקוריים
          </DialogTitle>
          <div className="space-y-1.5 mt-1">
            {sources.map((src) => {
              const reasonTxt = translateDiagnosis(src.reason_noa_name || src.reason || "", lang);
              return (
                <button
                  key={src.id || `${src.drug}-${src.injection_date}`}
                  type="button"
                  onClick={() => {
                    setListOpen(false);
                    setSelectedSource(src);
                  }}
                  className="w-full text-right rounded-lg border-2 p-2 transition active:scale-[0.99] bg-white"
                  style={{ borderColor: "#cbd5e1" }}
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-bold text-sm" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
                      {src.drug}
                    </span>
                    <span className="text-[0.6875rem] font-bold" dir="ltr" style={{ color: "#475569" }}>
                      {fmtDate(src.start_date || src.injection_date)}
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-1.5 mt-1">
                    {src.treatment_type && (
                      <span className="rounded-md px-1.5 py-0.5 text-[0.6875rem] font-bold" style={{ backgroundColor: "#EFF4FA", color: "#1B365D" }}>
                        {translateTreatmentType(src.treatment_type, lang)}
                      </span>
                    )}
                    {reasonTxt && (
                      <span className="inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[0.6875rem] font-bold" style={{ backgroundColor: "#eef2ff", borderColor: "#c7d2fe", color: "#3730a3" }}>
                        <Stethoscope className="w-3 h-3 shrink-0" />
                        {reasonTxt}
                      </span>
                    )}
                    {src.dose && (
                      <span className="text-[0.6875rem] font-bold" style={{ color: "#475569" }}>
                        {src.dose}
                      </span>
                    )}
                  </div>
                </button>
              );
            })}
          </div>
        </DialogContent>
      </Dialog>

      <TreatmentDetailsDialog
        task={selectedSource}
        open={Boolean(selectedSource)}
        onOpenChange={(o) => {
          if (!o) setSelectedSource(null);
        }}
        onDeleted={onDeleted}
      />

      <CowInfoDialog
        cowNumber={task.cow_number}
        task={sources[0] || task}
        open={cowOpen}
        onOpenChange={setCowOpen}
      />
    </div>
  );
}