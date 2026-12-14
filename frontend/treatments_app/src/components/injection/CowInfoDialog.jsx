import React, { useEffect, useMemo, useState } from "react";
import { Dialog, DialogContent, DialogClose, DialogTitle } from "@/components/ui/dialog";
import { Loader2, X } from "lucide-react";
import CowTreatmentsList from "./CowTreatmentsList";
import CowDiagnosisList from "./CowDiagnosisList";
import CowStatTiles from "./CowStatTiles";
import CowProfileChips from "./CowProfileChips";
import SpeakButton from "./SpeakButton";
import useVetCowSummary from "@/hooks/useVetCowSummary";
import { buildCowSpeech } from "@/lib/cowSpeech";
import { CS } from "@/lib/cowSummaryTranslations";
import { isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import { farmData } from "@/lib/farmData";

// Cow summary popup — opened from the cow number on a card. Shows the cow's
// latest diagnosis and production figures (from the vet app) and all of its
// treatment courses in this app.
export default function CowInfoDialog({ cowNumber, open, onOpenChange }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const vet = useVetCowSummary(cowNumber, open);
  const [tasks, setTasks] = useState(null);

  useEffect(() => {
    let alive = true;
    if (!open || !cowNumber) return undefined;
    setTasks(null);
    farmData
      .filter("InjectionTask", { cow_number: cowNumber }, "-injection_date", 100)
      .then((items) => {
        if (alive) setTasks(items);
      })
      .catch(() => {
        if (alive) setTasks([]);
      });
    return () => {
      alive = false;
    };
  }, [open, cowNumber]);

  const speech = useMemo(
    () => (vet.status === "ready" ? buildCowSpeech(cowNumber, vet.data, lang) : ""),
    [vet, cowNumber, lang]
  );

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        dir={rtl ? "rtl" : "ltr"}
        className="max-w-[92vw] sm:max-w-sm max-h-[88vh] overflow-y-auto p-3 gap-0 [&>button.opacity-70]:hidden"
      >
        <DialogClose
          aria-label="סגור"
          className="absolute top-2 left-2 rounded-full border flex items-center justify-center transition active:scale-95"
          style={{ width: 44, height: 44, backgroundColor: "#ffffff", borderColor: "#cbd5e1", color: "#334155" }}
        >
          <X className="w-6 h-6" strokeWidth={2.5} />
        </DialogClose>

        <DialogTitle className="sr-only">{CS.title[lang] || CS.title.he}</DialogTitle>

        <div className="pl-12 min-h-[44px]">
          <div className="text-[0.6875rem] font-bold" style={{ color: "#475569" }}>
            {CS.title[lang] || CS.title.he}
          </div>
          <div className="flex items-center gap-3 mt-0.5">
            <span
              className="text-3xl font-bold leading-none"
              style={{ color: "#064e3b", fontFamily: "var(--font-heading)" }}
            >
              {cowNumber}
            </span>
            <SpeakButton text={speech} />
          </div>
        </div>

        {vet.status === "loading" && (
          <div className="flex justify-center py-6">
            <Loader2 className="w-6 h-6 animate-spin" style={{ color: "#004d40" }} />
          </div>
        )}

        {vet.status === "error" && (
          <p className="text-[0.75rem] font-bold mt-3" style={{ color: "#b91c1c" }}>
            {CS.loadError[lang] || CS.loadError.he}
          </p>
        )}

        {vet.status === "ready" && (
          <>
            <CowProfileChips profile={vet.data.profile} />
            <div className="mt-3">
              <CowDiagnosisList diagnoses={vet.data.diagnoses} />
            </div>
            <div className="mt-3">
              <CowStatTiles stats={vet.data.stats} />
            </div>
          </>
        )}

        <CowTreatmentsList tasks={tasks} />
      </DialogContent>
    </Dialog>
  );
}