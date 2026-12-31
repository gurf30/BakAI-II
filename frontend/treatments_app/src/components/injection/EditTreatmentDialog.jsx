import React, { useEffect, useMemo, useState } from "react";
import moment from "moment";
import { X } from "lucide-react";
import { base44 } from "@/api/base44Client";
import {
  Dialog,
  DialogContent,
  DialogClose,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useToast } from "@/components/ui/use-toast";
import { AT, T, ET, inDeviceLang, isRtlLang } from "@/lib/injectionTranslations";
import { translateLeg } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { farmData } from "@/lib/farmData";
import { REASONS, LEGS, DEFAULT_LEG, resolveReason } from "@/lib/treatmentReasons";
import { drugLabelFor } from "@/lib/drugLabel";
import CowPicker from "./CowPicker";
import DrugPicker from "./DrugPicker";
import NoaDiagnosisPicker from "./NoaDiagnosisPicker";
import TrilingualText from "./TrilingualText";

const d10 = (v) => (v ? String(v).slice(0, 10) : "");

const inputStyle = {
  backgroundColor: "#ffffff",
  borderColor: "#cbd5e1",
  color: "#0f172a",
  fontFamily: "var(--font-body)",
};

const SECTIONS = [
  { value: "treatment", label: ET.sectionTreatment },
  { value: "sync", label: ET.sectionSync },
  { value: "discard", label: ET.sectionDiscard },
];

// Common methods the owner asked for, kept even when the catalog is thin.
const BASE_METHODS = ["הזרקה לשריר", "הזרקה תת-עורית", "בקבוק", "אחר"];

const ERROR = {
  cow: "הפרה לא קיימת בעדר",
  drug: "יש לבחור תרופה מהקטלוג",
  injectionDate: "יש למלא תאריך הזרקה",
  startDate: "יש למלא תאריך התחלה",
  endDate: "תאריך הסיום מוקדם מתאריך ההתחלה",
  reason: "יש לבחור אבחנה מרשימת נועה",
};

// Best-effort match of a stored drug label ("RIMADYL-18CC") back to a catalog
// drug. Longest name first so "RIMADYL LA" wins over "RIMADYL".
function matchDrugId(drugs, label) {
  const up = String(label || "").toUpperCase();
  if (!up) return "";
  const sorted = [...drugs].sort(
    (a, b) => String(b.name || "").length - String(a.name || "").length
  );
  const found = sorted.find(
    (d) =>
      up === String(d.name || "").toUpperCase() ||
      up.startsWith(`${String(d.name || "").toUpperCase()}-`)
  );
  return found?.id || "";
}

function buildForm(task, drugs) {
  const leg = LEGS.find((l) => l.label === task.reason_leg)?.id || DEFAULT_LEG;
  return {
    injection_date: d10(task.injection_date),
    cow_number: task.cow_number || "",
    drugId: matchDrugId(drugs, task.drug),
    dose: task.dose || "",
    section: task.section || "treatment",
    treatment_type: task.treatment_type || "",
    times_per_day: task.times_per_day || "1",
    start_date: d10(task.start_date),
    end_date: d10(task.end_date),
    reason: task.reason || "",
    leg,
    diag: task.reason_noa_code
      ? { code: task.reason_noa_code, name: task.reason_noa_name || "" }
      : null,
    note: task.reason_note || "",
    milk_required: task.milk_discard_required === true,
    milk_until: d10(task.milk_discard_until),
    done: task.done === true,
  };
}

export default function EditTreatmentDialog({ task, open, onOpenChange, onSaved }) {
  const { lang } = useLang();
  const { canDelete } = useAccessGate();
  const rtl = isRtlLang(lang);
  const { toast } = useToast();
  const tr = (key) => inDeviceLang(AT[key], lang);
  const et = (key) => inDeviceLang(ET[key], lang);

  const [cows, setCows] = useState([]);
  const [drugs, setDrugs] = useState([]);
  const [allDrugs, setAllDrugs] = useState([]);
  const [methods, setMethods] = useState([]);
  const [diagnoses, setDiagnoses] = useState([]);
  const [course, setCourse] = useState([]);
  const [form, setForm] = useState(null);
  const [errors, setErrors] = useState({});
  const [updateAll, setUpdateAll] = useState(false);
  const [saving, setSaving] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    if (!open || !task) return;
    let alive = true;
    setErrors({});
    setSaving(false);
    setUpdateAll(false);
    setForm(null);
    setLoading(true);
    (async () => {
      try {
        const [cowList, drugList, methodList, diagList, coursePage] = await Promise.all([
          farmData.list("AllowedCow", "-created_date", 500),
          base44.entities.DrugCatalog.list("-created_date", 500),
          base44.entities.MethodCatalog.list("-created_date", 500),
          farmData.list("NoaDiagnosis", "-created_date", 500),
          farmData.filter(
            "InjectionTask",
            {
              cow_number: task.cow_number,
              drug: task.drug,
              start_date: task.start_date || task.injection_date,
            },
            undefined,
            100
          ),
        ]);
        if (!alive) return;
        const sortedDrugs = (drugList || []).sort((a, b) =>
          String(a.name || "").localeCompare(String(b.name || ""), "he")
        );
        setCows(
          (cowList || [])
            .map((c) => c.cow_number)
            .filter(Boolean)
            .sort((a, b) => a.localeCompare(b, "he", { numeric: true }))
        );
        const matchedId = matchDrugId(sortedDrugs, task.drug);
        setAllDrugs(sortedDrugs);
        setDrugs(sortedDrugs.filter((d) => d.in_picker !== false || d.id === matchedId));
        setMethods((methodList || []).map((m) => m.name).filter(Boolean));
        setDiagnoses(
          (diagList || [])
            .filter((d) => d.in_use)
            .sort(
              (a, b) =>
                String(a.topic || "").localeCompare(String(b.topic || ""), "he") ||
                (a.code || 0) - (b.code || 0)
            )
        );
        setCourse(coursePage || []);
        setForm(buildForm(task, sortedDrugs));
      } catch (e) {
        console.error("Failed to load treatment for editing", e);
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [open, task?.id]);

  const set = (field, value) => {
    setForm((prev) => (prev ? { ...prev, [field]: value } : prev));
    setErrors((prev) => {
      if (!prev[field]) return prev;
      const next = { ...prev };
      delete next[field];
      return next;
    });
  };

  const methodOptions = useMemo(() => {
    const list = [
      ...(form?.treatment_type ? [form.treatment_type] : []),
      ...methods,
      ...BASE_METHODS,
    ];
    return [...new Set(list.filter(Boolean))];
  }, [methods, form?.treatment_type]);

  const validate = () => {
    const e = {};
    if (!form.cow_number || !cows.includes(form.cow_number)) e.cow_number = ERROR.cow;
    if (!form.drugId || !allDrugs.some((d) => d.id === form.drugId)) e.drugId = ERROR.drug;
    if (!moment(form.injection_date, "YYYY-MM-DD", true).isValid())
      e.injection_date = ERROR.injectionDate;
    if (!moment(form.start_date, "YYYY-MM-DD", true).isValid()) e.start_date = ERROR.startDate;
    else if (form.end_date && form.end_date < form.start_date) e.end_date = ERROR.endDate;
    if (form.section === "treatment" && !form.reason) e.reason = tr("errReason") || "נא לבחור סיבה לטיפול";
    if (form.reason === "אחר" && !resolveReason(form.reason, form.leg, form.diag))
      e.reason = ERROR.reason;
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const save = async () => {
    if (!form || !task) return;
    if (!validate()) return;

    const drug = allDrugs.find((d) => d.id === form.drugId) || drugs.find((d) => d.id === form.drugId);
    const drugLabel = drugLabelFor(drug, form.treatment_type, form.dose || drug.dose);
    const reasonMeta = resolveReason(form.reason, form.leg, form.diag);
    const milkUntil = form.milk_required ? form.milk_until || null : null;
    // a row that never carried milk data keeps it untouched when the box stays off
    const milkFields = form.milk_required
      ? {
          milk_discard_required: true,
          milk_discard_until: milkUntil,
          milk_ok_date: milkUntil
            ? moment(milkUntil).add(1, "day").format("YYYY-MM-DD")
            : task.milk_ok_date || null,
        }
      : task.milk_discard_required === true
        ? {
            milk_discard_required: false,
            milk_discard_until: null,
            milk_ok_date: task.milk_ok_date || null,
          }
        : {
            milk_discard_until: task.milk_discard_until || null,
            milk_ok_date: task.milk_ok_date || null,
          };

    const shared = {
      section: form.section,
      cow_number: form.cow_number,
      drug: drugLabel,
      dose: String(form.dose || "").trim() || null,
      treatment_type: form.treatment_type || null,
      times_per_day: String(form.times_per_day || "").trim() || null,
      start_date: form.start_date,
      end_date: form.end_date || null,
      reason: form.reason || null,
      reason_noa_code: reasonMeta?.code ?? null,
      reason_noa_name: reasonMeta?.name ?? null,
      reason_leg: reasonMeta?.leg ?? null,
      reason_note: String(form.note || "").trim() || null,
      ...milkFields,
      image_url: drug.info_url || task.image_url || null,
    };

    setSaving(true);
    try {
      await farmData.update("InjectionTask", task.id, {
        ...shared,
        injection_date: form.injection_date,
        done: Boolean(form.done),
        done_at: form.done ? task.done_at || new Date().toISOString() : null,
      });

      // protocol / multi-day course — move the other days by the same offset
      const siblings = course.filter((r) => r.id !== task.id);
      if (updateAll && siblings.length > 0) {
        const delta = moment(form.injection_date).diff(d10(task.injection_date), "days");
        await farmData.bulkUpdate(
          "InjectionTask",
          siblings.map((r) => ({
            id: r.id,
            ...shared,
            injection_date: moment(d10(r.injection_date))
              .add(delta, "days")
              .format("YYYY-MM-DD"),
          }))
        );
      }

      toast({ title: et("savedToast") });
      onOpenChange(false);
      onSaved?.();
      window.dispatchEvent(new Event("injection-tasks-changed"));
    } catch (e) {
      console.error("Failed to update treatment", e);
      setErrors({ save: tr("errSave") });
    } finally {
      setSaving(false);
    }
  };

  const selectedSection = SECTIONS.find((s) => s.value === form?.section);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        dir={rtl ? "rtl" : "ltr"}
        className="max-w-[92vw] sm:max-w-sm max-h-[88vh] overflow-y-auto p-3 gap-2 [&>button.opacity-70]:hidden"
      >
        <DialogClose
          aria-label={tr("close")}
          className="absolute top-2 left-2 rounded-full border flex items-center justify-center transition active:scale-95"
          style={{
            width: 44,
            height: 44,
            backgroundColor: "#ffffff",
            borderColor: "#cbd5e1",
            color: "#334155",
          }}
        >
          <X className="w-6 h-6" strokeWidth={2.5} />
        </DialogClose>

        <DialogTitle className="sr-only">{et("editTitle")}</DialogTitle>
        <div
          className={`font-bold text-sm leading-tight ${rtl ? "text-right pr-12" : "text-left pl-12"}`}
          style={{ fontFamily: "var(--font-heading)" }}
        >
          <TrilingualText stack t={ET.editTitle} />
        </div>

        {loading || !form ? (
          <div className="flex justify-center py-8">
            <div className="w-7 h-7 border-4 border-slate-200 border-t-[#2563EB] rounded-full animate-spin" />
          </div>
        ) : (
          <div className="space-y-2.5">
            {/* injection date */}
            <Field label={<TrilingualText stack t={ET.injectionDate} />} error={errors.injection_date}>
              <input
                type="date"
                value={form.injection_date}
                onChange={(e) => set("injection_date", e.target.value)}
                className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                style={inputStyle}
              />
            </Field>

            {/* cow */}
            <Field label={<TrilingualText stack t={AT.cow} />} error={errors.cow_number}>
              <CowPicker
                cows={cows}
                value={form.cow_number}
                onChange={(v) => set("cow_number", v)}
                rtl={rtl}
              />
            </Field>

            {/* drug */}
            <Field label={<TrilingualText stack t={T.drug} />} error={errors.drugId}>
              <DrugPicker
                drugs={drugs}
                value={form.drugId}
                onSelect={(id) => set("drugId", id)}
                rtl={rtl}
              />
            </Field>

            {/* dose */}
            <Field label={<TrilingualText stack t={T.dose} />}>
              <input
                type="text"
                value={form.dose}
                onChange={(e) => set("dose", e.target.value)}
                className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                style={inputStyle}
              />
            </Field>

            {/* section */}
            <Field label={<TrilingualText stack t={ET.section} />}>
              <Select
                value={form.section}
                onValueChange={(v) => set("section", v)}
                dir={rtl ? "rtl" : "ltr"}
              >
                <SelectTrigger
                  className="w-full min-h-11 rounded-lg text-sm font-semibold"
                  style={inputStyle}
                >
                  <SelectValue>{selectedSection ? selectedSection.label[lang] || selectedSection.label.he : form.section}</SelectValue>
                </SelectTrigger>
                <SelectContent dir={rtl ? "rtl" : "ltr"} position="popper">
                  {SECTIONS.map((s) => (
                    <SelectItem key={s.value} value={s.value} className="text-sm font-semibold">
                      {s.label[lang] || s.label.he}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            {/* treatment type */}
            <Field label={<TrilingualText stack t={AT.method} />}>
              <Select
                value={form.treatment_type}
                onValueChange={(v) => set("treatment_type", v)}
                dir={rtl ? "rtl" : "ltr"}
              >
                <SelectTrigger
                  className="w-full min-h-11 rounded-lg text-sm font-semibold"
                  style={inputStyle}
                >
                  <SelectValue placeholder={tr("chooseMethod")} />
                </SelectTrigger>
                <SelectContent dir={rtl ? "rtl" : "ltr"} position="popper" className="max-h-64">
                  {methodOptions.map((m) => (
                    <SelectItem key={m} value={m} className="text-sm font-semibold">
                      {m}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </Field>

            {/* times per day */}
            <Field label={<TrilingualText stack t={T.timesPerDay} />}>
              <input
                type="number"
                min={1}
                inputMode="numeric"
                value={form.times_per_day}
                onChange={(e) => set("times_per_day", e.target.value)}
                className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                style={inputStyle}
              />
            </Field>

            {/* start + end */}
            <div className="grid grid-cols-2 gap-2">
              <Field label={<TrilingualText stack t={AT.startDate} />} error={errors.start_date}>
                <input
                  type="date"
                  value={form.start_date}
                  onChange={(e) => set("start_date", e.target.value)}
                  className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                  style={inputStyle}
                />
              </Field>
              <Field label={<TrilingualText stack t={T.endDate} />} error={errors.end_date}>
                <input
                  type="date"
                  value={form.end_date}
                  onChange={(e) => set("end_date", e.target.value)}
                  className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                  style={inputStyle}
                />
              </Field>
            </div>

            {/* reason */}
            <Field label={<TrilingualText stack t={AT.reason} />} error={errors.reason}>
              <div className="flex flex-wrap gap-1.5">
                {REASONS.map((r) => {
                  const active = form.reason === r.he;
                  return (
                    <button
                      key={r.he}
                      type="button"
                      onClick={() => set("reason", r.he)}
                      className="rounded-full border-2 px-3 py-1.5 text-[0.75rem] font-bold leading-none transition active:scale-95"
                      style={{
                        backgroundColor: active ? "#2B4C7E" : "#ffffff",
                        borderColor: active ? "#2B4C7E" : "#cbd5e1",
                        color: active ? "#ffffff" : "#334155",
                        fontFamily: "var(--font-body)",
                      }}
                    >
                      {inDeviceLang(AT[r.key], lang)}
                    </button>
                  );
                })}
              </div>

              {form.reason === "צליעה" && (
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {LEGS.map((l) => {
                    const active = form.leg === l.id;
                    return (
                      <button
                        key={l.id}
                        type="button"
                        onClick={() => set("leg", l.id)}
                        className="rounded-lg border-2 px-2.5 py-1.5 text-[0.75rem] font-bold leading-none transition active:scale-95"
                        style={{
                          backgroundColor: active ? "#2B4C7E" : "#ffffff",
                          borderColor: active ? "#2B4C7E" : "#cbd5e1",
                          color: active ? "#ffffff" : "#334155",
                          fontFamily: "var(--font-body)",
                        }}
                      >
                        {translateLeg(l.label, lang)}
                      </button>
                    );
                  })}
                </div>
              )}

              {form.reason === "אחר" && (
                <div className="space-y-1 pt-1">
                  <NoaDiagnosisPicker
                    diagnoses={diagnoses}
                    value={form.diag}
                    onSelect={(d) => set("diag", d)}
                    rtl={rtl}
                    placeholder={inDeviceLang(AT.chooseDiagnosis, lang)}
                    searchPlaceholder={inDeviceLang(AT.searchDiagnosis, lang)}
                    emptyText={inDeviceLang(AT.noDiagnosis, lang)}
                  />
                </div>
              )}

              {form.reason && (
                <div className="pt-1">
                  <input
                    type="text"
                    value={form.note}
                    onChange={(e) => set("note", e.target.value)}
                    placeholder={inDeviceLang(AT.noteLabel, lang)}
                    className="w-full rounded-lg border px-3 h-10 text-sm font-semibold"
                    style={inputStyle}
                  />
                </div>
              )}
            </Field>

            {/* milk discard */}
            <div className="space-y-1">
              <label className="flex items-center gap-2 min-h-11">
                <input
                  type="checkbox"
                  checked={form.milk_required}
                  onChange={(e) => set("milk_required", e.target.checked)}
                  className="h-5 w-5 shrink-0 accent-red-600"
                />
                <span className="text-[0.6875rem] font-bold" style={{ color: "#475569" }}>
                  <TrilingualText stack t={T.milkDiscard} />
                </span>
              </label>
              {form.milk_required && (
                <Field label={<TrilingualText stack t={T.milkDiscardUntil} />}>
                  <input
                    type="date"
                    value={form.milk_until}
                    onChange={(e) => set("milk_until", e.target.value)}
                    className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                    style={inputStyle}
                  />
                </Field>
              )}
            </div>

            {/* done */}
            <label className="flex items-center gap-2 min-h-11">
              <input
                type="checkbox"
                checked={form.done}
                onChange={(e) => set("done", e.target.checked)}
                className="h-5 w-5 shrink-0 accent-[#2563EB]"
              />
              <span className="text-[0.6875rem] font-bold" style={{ color: "#475569" }}>
                <TrilingualText stack t={T.done} />
              </span>
            </label>

            {/* multi-day course */}
            {course.length > 1 && (
              <label
                className="flex items-center gap-2 rounded-lg border px-2.5 py-2"
                style={{ backgroundColor: "#EFF4FA", borderColor: "#B6C7DE" }}
              >
                <input
                  type="checkbox"
                  checked={updateAll}
                  onChange={(e) => setUpdateAll(e.target.checked)}
                  className="h-5 w-5 shrink-0 accent-[#1B365D]"
                />
                <span className="text-[0.6875rem] font-bold" style={{ color: "#1B365D" }}>
                  <TrilingualText stack t={ET.updateAllDays} />
                </span>
              </label>
            )}

            {errors.save && (
              <div className="text-[0.6875rem] font-bold" style={{ color: "#dc2626" }}>
                {errors.save}
              </div>
            )}

            <button
              type="button"
              onClick={save}
              disabled={saving}
              className="w-full h-12 rounded-lg font-bold text-white text-sm transition active:scale-[0.98] disabled:opacity-60"
              style={{ backgroundColor: "#2B4C7E", fontFamily: "var(--font-heading)" }}
            >
              {saving ? <TrilingualText stack t={AT.saving} /> : <TrilingualText stack t={AT.save} />}
            </button>

            {canDelete && (
              <button
                type="button"
                disabled={saving}
                onClick={async () => {
                  if (!window.confirm("למחוק את הטיפול מהרשימה? (הרשאה למנהל רפת בלבד)")) return;
                  setSaving(true);
                  try {
                    await farmData.delete("InjectionTask", task.id);
                    toast({ title: "הטיפול נמחק" });
                    onOpenChange(false);
                    onSaved?.();
                    window.dispatchEvent(new Event("injection-tasks-changed"));
                  } catch (e) {
                    setErrors({ save: e?.message || tr("errSave") });
                  } finally {
                    setSaving(false);
                  }
                }}
                className="w-full h-10 rounded-lg font-bold text-xs border transition active:scale-[0.98]"
                style={{ backgroundColor: "#fef2f2", borderColor: "#fca5a5", color: "#b91c1c" }}
              >
                מחק טיפול (מנהל רפת)
              </button>
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Field({ label, error, children }) {
  return (
    <div className="space-y-1">
      <span className="text-[0.6875rem] font-bold leading-tight" style={{ color: "#475569" }}>
        {label}
      </span>
      {children}
      {error && (
        <div className="text-[0.6875rem] font-bold leading-tight" style={{ color: "#dc2626" }}>
          {error}
        </div>
      )}
    </div>
  );
}