import React, { useState, useEffect } from "react";
import { Dialog, DialogContent, DialogClose, DialogTitle } from "@/components/ui/dialog";
import { X, Milk, MilkOff, PenLine } from "lucide-react";
import moment from "moment";
import { Image } from "@/components/ui/image";
import TrilingualText from "./TrilingualText";
import ReasonChip from "./ReasonChip";
import useTreatmentCourse from "@/hooks/useTreatmentCourse";
import { T, AT, translateTreatmentType, inDeviceLang, isRtlLang } from "@/lib/injectionTranslations";
import { translateDiagnosis, translateLeg } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";
import { resolveDrugImage } from "@/lib/drugImage";
import { resolveMethodIcon } from "@/lib/methodIcon";

// "14/09/2026" instead of "2026-09-14"
const fmt = (d) => (d ? moment(d).format("DD/MM/YYYY") : "");
// "14/09 – 18/09/2026" (start first, works in RTL too)
const fmtRange = (s, e) => {
  if (s && e) return `${moment(s).format("DD/MM")} – ${moment(e).format("DD/MM/YYYY")}`;
  return fmt(s || e);
};

function Row({ label, value }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  if (value === null || value === undefined || value === "") return null;
  return (
    <div
      className="grid grid-cols-[1fr_auto] items-center gap-3 py-2 border-b last:border-b-0"
      style={{ borderColor: "#e2e8f0" }}
    >
      <span className="text-[0.625rem] font-medium leading-snug" style={{ color: "#64748b" }}>
        <TrilingualText stack t={label} />
      </span>
      <span
        className={`text-base font-bold leading-tight ${rtl ? "text-left" : "text-right"}`}
        style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
      >
        {value}
      </span>
    </div>
  );
}

// The treatment reason in words — the Noa diagnosis name, the lame leg when
// one was chosen, and the free-text note underneath. No diagnosis code.
function ReasonRow({ task }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const rawName = task?.reason_noa_name || task?.reason;
  if (!rawName) return null;
  const name = translateDiagnosis(rawName, lang);
  const leg = task.reason_leg && task.reason_leg !== "כללי" ? translateLeg(task.reason_leg, lang) : "";
  return (
    <div
      className="grid grid-cols-[1fr_auto] items-center gap-3 py-2 border-b last:border-b-0"
      style={{ borderColor: "#e2e8f0" }}
    >
      <span className="text-[0.625rem] font-medium leading-snug" style={{ color: "#64748b" }}>
        <TrilingualText stack t={AT.reason} />
      </span>
      <span
        className={`text-base font-bold leading-tight ${rtl ? "text-left" : "text-right"}`}
        style={{ color: "#3730a3", fontFamily: "var(--font-heading)" }}
      >
        {name}
        {leg ? ` · ${leg}` : ""}
        {task.reason_note ? (
          <span className="block text-[0.6875rem] font-semibold leading-snug mt-0.5" style={{ color: "#64748b" }}>
            {task.reason_note}
          </span>
        ) : null}
      </span>
    </div>
  );
}

function MilkRow({ label, date, danger }) {
  if (!date) return null;
  const chipStyle = danger
    ? { backgroundColor: "#fee2e2", color: "#b91c1c", borderColor: "#f87171" }
    : { backgroundColor: "#ECF7F0", color: "#1E5D38", borderColor: "#BAE0C8" };
  return (
    <div
      className="grid grid-cols-[1fr_auto] items-center gap-3 py-2 border-b last:border-b-0"
      style={{ borderColor: "#e2e8f0" }}
    >
      <span className="text-[0.625rem] font-semibold leading-snug" style={{ color: danger ? "#b91c1c" : "#1E5D38" }}>
        <TrilingualText stack t={label} />
      </span>
      <span
        className="rounded-full border px-3 py-1 text-sm font-bold text-center whitespace-nowrap flex items-center gap-1.5"
        style={chipStyle}
      >
        {danger ? (
          <MilkOff className="w-4 h-4 shrink-0" strokeWidth={2.5} />
        ) : (
          <Milk className="w-4 h-4 shrink-0" strokeWidth={2.5} />
        )}
        {fmt(date)}
      </span>
    </div>
  );
}

export default function TreatmentDetailsDialog({ task, open, onOpenChange, onDeleted }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const [fallbackImg, setFallbackImg] = useState(null);
  const [fallbackMethodImg, setFallbackMethodImg] = useState(null);
  // how many injection days this course holds, and how many are done
  const course = useTreatmentCourse(task);

  // catalog image fallback when the synced record has no image_url
  useEffect(() => {
    let alive = true;
    if (!task || task.image_url) {
      setFallbackImg(null);
      return;
    }
    resolveDrugImage(task.drug).then((url) => {
      if (alive) setFallbackImg(url);
    });
    return () => {
      alive = false;
    };
  }, [task, task?.id, task?.image_url, task?.drug]);

  // catalog icon — always resolved; it wins over the synced excel image
  useEffect(() => {
    let alive = true;
    if (!task) {
      setFallbackMethodImg(null);
      return;
    }
    resolveMethodIcon(task.treatment_type).then((url) => {
      if (alive) setFallbackMethodImg(url);
    });
    return () => {
      alive = false;
    };
  }, [task, task?.id, task?.treatment_type]);
  if (!task) return null;
  const isSync = task.section === "sync" || Boolean(task.protocol_name);
  // a row without stored dates still has a course: the day it was given through
  // the last day of its treatment
  const rangeStart = task.start_date || task.injection_date;
  const rangeEnd = task.end_date || task.course_end || task.injection_date;
  const milkUntil = task.milk_discard_until || task.milk_until;
  // the day's own course wins; the hook covers screens that show a bare row
  const courseTotal = task.course_total || (course ? course.total : 0);
  const courseDone =
    typeof task.course_done === "number" ? task.course_done : course ? course.done : 0;
  const drugImage = task.image_url || fallbackImg;
  const methodImage = fallbackMethodImg || task.method_image_url;
  const hasImage = drugImage || methodImage;

  return (
    <>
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

        <DialogTitle className="sr-only">
          {task.cow_number} — {task.drug}
        </DialogTitle>

        {/* header: big cow number, drug bold underneath */}
        <div className={rtl ? "text-right pr-12" : "text-left pl-12"}>
          <div
            className="text-3xl font-bold leading-none"
            style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}
          >
            {task.cow_number}
          </div>
          <div
            className="text-lg font-bold leading-tight mt-1"
            style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
          >
            {task.drug}
          </div>
          <ReasonChip task={task} />
          {task.source === "manual" && (
            <span
              title={inDeviceLang(T.addedInApp, lang)}
              aria-label={inDeviceLang(T.addedInApp, lang)}
              className="inline-flex items-center justify-center rounded-md p-0.5 border mt-1"
              style={{ backgroundColor: "#fef3c7", borderColor: "#fcd34d" }}
            >
              <PenLine className="w-2.5 h-2.5 shrink-0" style={{ color: "#b45309" }} strokeWidth={2.5} />
            </span>
          )}
        </div>

        {/* images side by side + treatment-type chip */}
        {hasImage && (
          <div className="flex gap-2 mt-2">
            {drugImage && (
              <Image
                src={drugImage}
                fittingType="fit"
                className="w-1/2 h-24 rounded-xl border"
                style={{ borderColor: "#e2e8f0", backgroundColor: "#f8fafc" }}
              />
            )}
            {methodImage && (
              <Image
                src={methodImage}
                fittingType="fit"
                className="w-1/2 h-24 rounded-xl border"
                style={{ borderColor: "#e2e8f0", backgroundColor: "#f8fafc" }}
              />
            )}
          </div>
        )}

        <div className="mt-2 mb-1">
          <span
            className="inline-block rounded-full border px-3 py-1 text-sm font-bold"
            style={{ backgroundColor: "#EFF4FA", color: "#2B4C7E", borderColor: "#B6C7DE" }}
          >
            {translateTreatmentType(task.treatment_type, lang)}
          </span>
        </div>

        {/* sync protocol chip — above the data rows */}
        {isSync && task.protocol_name && (
          <div className="mb-1.5">
            <span
              className="inline-block rounded-full border px-3 py-1 text-sm font-bold"
              style={{ backgroundColor: "#E7EEF6", color: "#2B4C7E", borderColor: "#B6C7DE" }}
            >
              <TrilingualText t={T.protocol} />: {task.protocol_name}
            </span>
          </div>
        )}

        {/* data rows — label column right, bold value column left */}
        <div>
          <ReasonRow task={task} />
          <Row label={T.dose} value={task.dose} />
          <Row
            label={isSync ? T.protocolPeriod : T.dateRange}
            value={<span dir="ltr">{fmtRange(rangeStart, rangeEnd)}</span>}
          />
          <Row label={T.injectionsCount} value={courseTotal ? String(courseTotal) : ""} />
          <Row label={T.doneCount} value={courseTotal ? `${courseDone}/${courseTotal}` : ""} />
          {isSync && task.protocol_steps && (
            <Row
              label={T.protocolSteps}
              value={
                <span
                  dir={rtl ? "rtl" : "ltr"}
                  className={`leading-snug break-words whitespace-normal ${rtl ? "text-right" : "text-left"}`}
                >
                  {task.protocol_steps}
                </span>
              }
            />
          )}
          <Row label={T.timesPerDay} value={task.times_per_day} />
          <MilkRow label={T.milkDiscardUntil} date={milkUntil} danger />
          <MilkRow label={T.milkOkDate} date={task.milk_ok_date} />
        </div>

      </DialogContent>
    </Dialog>
    </>
  );
}