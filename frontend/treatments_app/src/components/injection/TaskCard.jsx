import React, { useState, useEffect } from "react";
import { Check, Info, MilkOff, PenLine, Pencil } from "lucide-react";
import { useAccessGate } from "@/lib/AccessGateContext";
import EditTreatmentDialog from "./EditTreatmentDialog";
import { resolveDrugImage } from "@/lib/drugImage";
import { resolveMethodIcon } from "@/lib/methodIcon";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Image } from "@/components/ui/image";
import TrilingualText from "./TrilingualText";
import MethodIconDialog from "./MethodIconDialog";
import ReasonChip from "./ReasonChip";
import DryOffBadge from "./DryOffBadge";
import TreatmentDetailsDialog from "./TreatmentDetailsDialog";
import CowInfoDialog from "./CowInfoDialog";
import moment from "moment";
import { T, translateTreatmentType, isRtlLang, inDeviceLang, ET } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

const day = (d) => (d ? String(d).slice(0, 10) : "");

// Milk discard is active when the explicit flag is set, or derived from the
// saved dates: injection before milk_ok_date, or injection on/before
// milk_discard_until when milk_ok_date is missing.
function isMilkDiscardActive(task) {
  if (task.milk_discard_required === true) return true;
  const inj = day(task.injection_date);
  if (!inj) return false;
  if (task.milk_ok_date) return inj < day(task.milk_ok_date);
  if (task.milk_discard_until) return inj <= day(task.milk_discard_until);
  return false;
}

const fmtDate = (d) => {
  const s = day(d);
  return s ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : "";
};

// Discard cards hide the previously-injected drug; instead they show a
// device-language "discard milk" title with the whole discard period.
function discardLabel(lang) {
  return T.milkDiscard[lang] || T.milkDiscard.he;
}

// "01/10/2026 – 10/10/2026" — from the treatment start through the last
// discard day. Falls back to the end date alone when the start is missing.
function discardRange(task) {
  const start = fmtDate(task.start_date);
  const end = fmtDate(task.milk_discard_until || task.milk_ok_date);
  if (start && end) return `${start} – ${end}`;
  return end || "";
}

export default function TaskCard({ task, onToggle, onDeleted, hideToggle = false, isMilking }) {
  const { lang } = useLang();
  // Workers + admins can edit/document; delete is restricted inside EditTreatmentDialog via canDelete
  const { canEdit } = useAccessGate();
  const [editOpen, setEditOpen] = useState(false);
  const done = task.done;
  const isDiscardSection = task.section === "discard";
  const milkDiscardActive =
    task.section === "treatment" && isMilkDiscardActive(task);
  // G-Standard: red side strip for a problematic cow (milk discard / discard task)
  const problematic = isDiscardSection || milkDiscardActive;
  const [imgOpen, setImgOpen] = useState(false);
  const [methodImgOpen, setMethodImgOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [cowOpen, setCowOpen] = useState(false);
  // Owner rule: forbidden injection for a pregnant cow — full red card and a
  // double confirmation before it can be marked done
  const isPregnant = task.pregnant_warning === true;
  const [confirmOpen, setConfirmOpen] = useState(false);
  const handleToggle = () => {
    if (isPregnant) setConfirmOpen(true);
    else onToggle(task);
  };

  // catalog image fallback when the synced record has no image_url
  const [fallbackImg, setFallbackImg] = useState(null);
  // catalog icon fallback when the task has no method image
  const [fallbackMethodImg, setFallbackMethodImg] = useState(null);

  useEffect(() => {
    let alive = true;
    if (task.image_url || isDiscardSection) {
      setFallbackImg(null);
      return;
    }
    resolveDrugImage(task.drug).then((url) => {
      if (alive) setFallbackImg(url);
    });
    return () => {
      alive = false;
    };
  }, [task.id, task.drug, task.image_url, isDiscardSection]);

  useEffect(() => {
    let alive = true;
    resolveMethodIcon(task.treatment_type).then((url) => {
      if (alive) setFallbackMethodImg(url);
    });
    return () => {
      alive = false;
    };
  }, [task.id, task.treatment_type]);

  const drugImage = task.image_url || fallbackImg;
  // the catalog icon always wins; the synced excel image is only a fallback
  const methodImage = fallbackMethodImg || task.method_image_url;

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="relative overflow-hidden p-1 pr-2.5 rounded-lg border-2 transition-colors"
      style={{
        borderColor: isPregnant ? "#7f0000" : done ? "#93B4D8" : "#D6DFEA",
        backgroundColor: isPregnant ? "#C80000" : done ? "#EFF4FA" : "#ffffff",
        borderWidth: isPregnant ? 3 : undefined,
      }}
    >
      {isPregnant && (
        <div className="flex items-start gap-1.5 pb-0.5">
          <span aria-hidden="true" className="text-[1.625rem] leading-none shrink-0">
            ⚠️
          </span>
          <p className="text-[0.8125rem] font-extrabold leading-snug" style={{ color: "#ffffff" }}>
            {String(T.pregnantWarning[lang] || T.pregnantWarning.he).replace(
              "{d}",
              String(task.pregnant_days ?? "?")
            )}
          </p>
        </div>
      )}
      <span
        aria-hidden="true"
        className="absolute inset-y-0 right-0 w-1.5"
        style={{ backgroundColor: problematic ? "#b91c1c" : done ? "#1B365D" : "#2563EB" }}
      />
      {/* title row — cow number + drug name (both prominent) + checkbox */}
      <div className="flex items-start justify-between gap-1.5">
        <div className="flex items-end gap-2 min-w-0 flex-1">
          {/* cow number — tappable, opens the cow's info popup */}
          <button
            type="button"
            onClick={() => setCowOpen(true)}
            aria-label={task.cow_number}
            className="shrink-0 text-[1.1875rem] font-bold leading-none underline decoration-dotted underline-offset-2 active:scale-95 transition"
            style={{ color: isPregnant ? "#ffffff" : "#1B365D", fontFamily: "var(--font-heading)" }}
          >
            {task.cow_number}
          </button>
          <div className="flex-1 min-w-0 flex flex-wrap items-center gap-1.5">
            {isDiscardSection ? (
              <span
                className="text-[1rem] font-bold leading-tight break-words"
                style={{ color: "#b91c1c", fontFamily: "var(--font-heading)" }}
              >
                {discardLabel(lang)}{" "}
                <span dir="ltr" className="whitespace-nowrap">
                  {discardRange(task)}
                </span>
              </span>
            ) : (
              <span
                className="inline-flex items-center rounded-md px-1.5 py-0.5 text-[0.8125rem] font-bold leading-tight break-words"
                style={{
                  backgroundColor: isPregnant ? "rgba(255,255,255,0.18)" : "#EFF4FA",
                  color: isPregnant ? "#ffffff" : "#1B365D",
                  fontFamily: "var(--font-heading)",
                }}
              >
                {task.drug}
              </span>
            )}
            {task.course_total > 1 && (
              <span
                className="shrink-0 rounded-md px-1 py-0.5 text-[0.6875rem] font-bold leading-tight whitespace-nowrap"
                style={{
                  backgroundColor: isPregnant ? "rgba(255,255,255,0.18)" : "#f1f5f9",
                  color: isPregnant ? "#ffffff" : "#334155",
                }}
              >
                {(T.courseDay[lang] || T.courseDay.he)
                  .replace("{x}", String(task.course_day))
                  .replace("{y}", String(task.course_total))}
              </span>
            )}
            <DryOffBadge drug={task.drug} />
            <ReasonChip task={task} dark={isPregnant} />
            {task.source === "manual" && (
              <span
                title={inDeviceLang(T.addedInApp, lang)}
                aria-label={inDeviceLang(T.addedInApp, lang)}
                className="shrink-0 inline-flex items-center justify-center rounded-md p-0.5 border"
                style={{ backgroundColor: "#fef3c7", borderColor: "#f59e0b" }}
              >
                <PenLine className="w-2.5 h-2.5 shrink-0" style={{ color: "#92400e" }} strokeWidth={2.5} />
              </span>
            )}
            {isMilking !== false && (milkDiscardActive || isDiscardSection) && (
              <span
                title="שפיכת חלב / เทนมทิ้ง / പാൽ ഒഴിക്കുക"
                className="shrink-0 flex items-center gap-1 rounded-lg px-1.5 py-0.5 border"
                style={{ backgroundColor: "#fef2f2", borderColor: "#fca5a5" }}
              >
                <MilkOff className="w-4 h-4 shrink-0" style={{ color: "#dc2626" }} strokeWidth={2.5} />
                <span className="text-[0.5rem] font-bold leading-[1.4] text-right" style={{ color: "#b91c1c" }}>
                  <TrilingualText stack t={T.milkDiscard} />
                </span>
              </span>
            )}
            {isMilking !== false && task.milk_until && (
              <span
                className="shrink-0 rounded-md px-1 py-0.5 text-[0.6875rem] font-bold leading-tight whitespace-nowrap"
                style={{
                  backgroundColor: isPregnant ? "rgba(255,255,255,0.18)" : "#f8fafc",
                  color:
                    isPregnant
                      ? "#ffffff"
                      : task.milk_until > moment().format("YYYY-MM-DD")
                      ? "#b91c1c"
                      : "#15803d",
                }}
              >
                {T.milkUntil[lang] || T.milkUntil.he}{" "}
                <span dir="ltr">{moment(task.milk_until).format("DD/MM")}</span>
              </span>
            )}
          </div>
        </div>
        <div className="flex items-center gap-1.5 shrink-0">
          {!hideToggle && canEdit && (
            <button
              type="button"
              onClick={handleToggle}
              aria-label={done ? T.done[lang] || T.done.he : T.markDone[lang] || T.markDone.he}
              className="rounded-lg border-2 flex items-center justify-center transition-colors active:scale-95"
              style={{
                width: 26,
                height: 26,
                backgroundColor: done ? "#2563EB" : "#ffffff",
                borderColor: done ? "#2563EB" : "#cbd5e1",
              }}
            >
              {done && <Check className="w-4 h-4 text-white" strokeWidth={3} />}
            </button>
          )}
        </div>
      </div>

      {/* meta row — drug image, treatment type, checkbox */}
      <div className="flex items-center gap-1.5 mt-1">
        {/* drug image — hidden on discard cards to avoid confusion */}
        {drugImage && !isDiscardSection ? (
          <button
            type="button"
            onClick={() => setImgOpen(true)}
            aria-label="הצג תמונת תרופה"
            className="shrink-0 rounded-lg overflow-hidden border-2"
            style={{ width: 30, height: 30, borderColor: "#cbd5e1" }}
          >
            <Image
              src={drugImage}
              fittingType="fill"
              className="w-full h-full"
            />
          </button>
        ) : null}

        {/* treatment type + method image */}
        <div className="flex-1 min-w-0 text-[0.75rem] leading-tight flex items-center gap-1.5" style={{ color: isPregnant ? "#ffffff" : "#334155" }}>
          {methodImage ? (
            <button
              type="button"
              onClick={() => setMethodImgOpen(true)}
              aria-label="הצג תמונת שיטת טיפול"
              className="shrink-0 rounded-md overflow-hidden border-2"
              style={{ width: 24, height: 24, borderColor: "#cbd5e1" }}
            >
              <Image
                src={methodImage}
                fittingType="fill"
                className="w-full h-full"
              />
            </button>
          ) : null}
          <span className="min-w-0 flex items-center gap-1.5 flex-wrap">
            <span
              className="inline-block rounded-md px-1.5 py-0.5 text-[0.6875rem] font-bold truncate"
              style={{ backgroundColor: isPregnant ? "rgba(255,255,255,0.18)" : "#EFF4FA", color: isPregnant ? "#ffffff" : "#1B365D" }}
            >
              {translateTreatmentType(task.treatment_type, lang)}
            </span>
            {done && task.done_by && (
              <span
                translate="no"
                className="notranslate inline-block rounded-md px-1.5 py-0.5 text-[0.625rem] font-bold truncate"
                style={{ backgroundColor: "#E7EEF6", color: "#1B365D", border: "1px solid #B6C7DE" }}
              >
                ✓ {task.done_by}
              </span>
            )}
            {task._pendingSync && (
              <span
                className="inline-block rounded-md px-1.5 py-0.5 text-[0.625rem] font-bold whitespace-nowrap"
                style={{ backgroundColor: "#fffbeb", color: "#92400e", border: "1px solid #f59e0b" }}
              >
                ⏳ ממתין לרשת
              </span>
            )}
          </span>
        </div>

        {/* info — opens the treatment details */}
        <button
          type="button"
          onClick={() => setDetailsOpen(true)}
          aria-label={T.details[lang] || T.details.he}
          className="shrink-0 rounded-full border-2 flex items-center justify-center active:scale-95 transition-colors"
          style={{ width: 26, height: 26, borderColor: isPregnant ? "#ffffff" : "#1B365D", color: isPregnant ? "#ffffff" : "#1B365D", backgroundColor: isPregnant ? "rgba(255,255,255,0.18)" : "#ffffff" }}
        >
          <Info className="w-4 h-4" strokeWidth={2.5} />
        </button>

        {/* edit treatment — allowed for workers & managers */}
        {canEdit && (
          <>
            <button
              type="button"
              onClick={() => setEditOpen(true)}
              aria-label={ET.edit[lang] || ET.edit.he}
              className="shrink-0 rounded-full border-2 flex items-center justify-center active:scale-95 transition-colors"
              style={{ width: 26, height: 26, borderColor: "#2B4C7E", color: "#2B4C7E", backgroundColor: "#ffffff" }}
            >
              <Pencil className="w-3.5 h-3.5" strokeWidth={2.5} />
            </button>
          </>
        )}

      </div>

      {/* full-image modal */}
      <Dialog open={imgOpen} onOpenChange={setImgOpen}>
        <DialogContent className="max-w-[92vw] max-h-[88vh] p-2 flex items-center justify-center">
          <Image
            src={drugImage}
            fittingType="fit"
            className="w-full max-h-[78vh]"
          />
        </DialogContent>
      </Dialog>

      {/* details modal */}
      <TreatmentDetailsDialog task={task} open={detailsOpen} onOpenChange={setDetailsOpen} onDeleted={onDeleted} />

      {/* cow info modal */}
      <CowInfoDialog cowNumber={task.cow_number} open={cowOpen} onOpenChange={setCowOpen} />

      {/* double confirmation — "Pregnant cow! sure it was injected?" */}
      <AlertDialog open={confirmOpen} onOpenChange={setConfirmOpen}>
        <AlertDialogContent
          dir={isRtlLang(lang) ? "rtl" : "ltr"}
          className="max-w-[92vw] rounded-xl border-0"
          style={{ backgroundColor: "#C80000" }}
        >
          <AlertDialogHeader>
            <AlertDialogTitle
              className="text-white text-xl font-extrabold text-center"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              {T.pregnantConfirmTitle[lang] || T.pregnantConfirmTitle.he}
            </AlertDialogTitle>
          </AlertDialogHeader>
          <div className="flex gap-2 justify-center">
            <AlertDialogAction
              onClick={() => onToggle(task)}
              className="flex-1 rounded-lg font-extrabold"
              style={{
                height: 52,
                backgroundColor: "#ffffff",
                color: "#C80000",
                fontSize: "1rem",
                fontFamily: "var(--font-heading)",
              }}
            >
              {T.confirmYes[lang] || T.confirmYes.he}
            </AlertDialogAction>
            <AlertDialogCancel
              className="flex-1 rounded-lg font-extrabold"
              style={{
                height: 52,
                backgroundColor: "rgba(255,255,255,0.18)",
                color: "#ffffff",
                fontSize: "1rem",
                marginTop: 0,
              }}
            >
              {T.confirmNo[lang] || T.confirmNo.he}
            </AlertDialogCancel>
          </div>
        </AlertDialogContent>
      </AlertDialog>

      {/* enlarged method icon + trilingual caption */}
      <MethodIconDialog
        open={methodImgOpen}
        onOpenChange={setMethodImgOpen}
        iconUrl={methodImage}
        treatmentType={task.treatment_type}
      />

      {/* editing — allowed for workers & managers (delete inside restricted to managers) */}
      {canEdit && (
        <>
          <EditTreatmentDialog
            task={task}
            open={editOpen}
            onOpenChange={setEditOpen}
            onSaved={onDeleted}
          />
        </>
      )}
    </div>
  );
}