import React, { useState, useEffect, useMemo } from "react";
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
import { AT, T, inDeviceLang, isRtlLang } from "@/lib/injectionTranslations";
import { translateLeg } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";
import { farmData } from "@/lib/farmData";
import TrilingualText from "@/components/injection/TrilingualText";
import NoaDiagnosisPicker from "@/components/injection/NoaDiagnosisPicker";
import DrugPicker from "@/components/injection/DrugPicker";
import CowPicker from "@/components/injection/CowPicker";
import { drugLabelFor } from "@/lib/drugLabel";
import { REASONS, LEGS, DEFAULT_LEG, resolveReason } from "@/lib/treatmentReasons";

// parse a positive int out of catalog string fields ("3", " 18CC " -> 18)
const posInt = (v, fallback = 0) => {
  const n = parseInt(String(v ?? "").trim(), 10);
  return Number.isFinite(n) && n > 0 ? n : fallback;
};

const normMethod = (s) =>
  String(s || "")
    .replace(/[\s\-'"׳״]/g, "")
    .replace("הזרקת", "הזרקה")
    .trim();

const inputStyle = {
  backgroundColor: "#ffffff",
  borderColor: "#cbd5e1",
  color: "#0f172a",
  fontFamily: "var(--font-body)",
};

export default function AddTreatmentDialog({ open, onOpenChange, onSaved }) {
  const { toast } = useToast();
  // single-language UI — strings follow the selected language and its direction
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const tr = (key) => inDeviceLang(AT[key], lang);
  const [cows, setCows] = useState([]);
  const [drugs, setDrugs] = useState([]);
  const [methods, setMethods] = useState([]);
  // method name → catalog icon, so manual records carry the same image as the
  // excel-synced ones
  const [methodIcons, setMethodIcons] = useState({});
  // Noa's diagnosis catalog, used only by the "אחר" reason picker
  const [diagnoses, setDiagnoses] = useState([]);

  // required reason — one of the quick reasons, or "אחר" with a Noa diagnosis
  const [reason, setReason] = useState("");
  const [leg, setLeg] = useState(DEFAULT_LEG);
  const [diag, setDiag] = useState(null);
  const [note, setNote] = useState("");

  const [cow, setCow] = useState("");

  // a cow number is only accepted when it exists in AllowedCow (the herd)
  const cowValid = cow !== "" && cows.includes(cow);

  const [drugId, setDrugId] = useState("");
  const [method, setMethod] = useState("");
  const [startDate, setStartDate] = useState(moment().format("YYYY-MM-DD"));
  const [injections, setInjections] = useState("1");
  const [perDay, setPerDay] = useState("1");
  const [dose, setDose] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [warn, setWarn] = useState("");

  // reload catalogs on every open + reset the form
  useEffect(() => {
    if (!open) return;
    setCow("");
    setDrugId("");
    setMethod("");
    setError("");
    setStartDate(moment().format("YYYY-MM-DD"));
    setInjections("1");
    setPerDay("1");
    setDose("");
    setWarn("");
    setReason("");
    setLeg(DEFAULT_LEG);
    setDiag(null);
    setNote("");
    (async () => {
      try {
        const [cowList, drugList, methodList, diagList] = await Promise.all([
          farmData.list("AllowedCow", "-created_date", 500),
          base44.entities.DrugCatalog.list("-created_date", 500),
          base44.entities.MethodCatalog.list("-created_date", 500),
          farmData.list("NoaDiagnosis", "-created_date", 500),
        ]);
        setCows(
          (cowList || [])
            .map((c) => c.cow_number)
            .filter(Boolean)
            .sort((a, b) => a.localeCompare(b, "he", { numeric: true }))
        );
        setDrugs(
          (drugList || [])
            // drugs marked in_picker=false are not offered in the add form —
            // existing treatments of theirs keep showing as before
            .filter((d) => d.in_picker !== false)
            .sort((a, b) =>
              (a.name || "").localeCompare(b.name || "", "he")
            )
        );
        setMethods((methodList || []).map((m) => m.name).filter(Boolean));
        setMethodIcons(
          Object.fromEntries(
            (methodList || [])
              .filter((m) => m.name && m.icon_url)
              .map((m) => [m.name, m.icon_url])
          )
        );
        setDiagnoses(
          (diagList || [])
            .filter((d) => d.in_use)
            .sort(
              (a, b) =>
                (a.topic || "").localeCompare(b.topic || "", "he") ||
                (a.code || 0) - (b.code || 0)
            )
        );
      } catch (e) {
        console.error("Failed to load catalogs", e);
        setError(tr("errLoad"));
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);

  // picking a drug autofills its defaults (still editable)
  const onDrugChange = (id) => {
    setDrugId(id);
    const d = drugs.find((x) => x.id === id);
    if (d) {
      const rawMethod = String(d.method || "").trim();
      const matchedMethod = rawMethod
        ? methods.find((m) => normMethod(m) === normMethod(rawMethod)) || rawMethod
        : "";
      setMethod(matchedMethod);
      setInjections(String(posInt(d.default_injections, 1)));
      setPerDay(String(posInt(d.per_day, 1)));
      setDose(String(d.dose || ""));
    }
  };

  const methodOptions = useMemo(() => {
    if (!method || methods.includes(method)) return methods;
    return [method, ...methods];
  }, [methods, method]);

  const save = async () => {
    setError("");
    setWarn("");
    if (!cow) return setError(tr("errCow"));
    if (!cows.includes(cow)) return setError(tr("errCowMissing"));
    const drug = drugs.find((x) => x.id === drugId);
    if (!drug) return setError(tr("errDrug"));
    if (!method) return setError(tr("errMethod"));
    if (!reason) return setError(tr("errReason"));
    const reasonMeta = resolveReason(reason, leg, diag);
    if (!reasonMeta) return setError(tr("errNoa"));
    const injCount = posInt(injections, 0);
    const perDayCount = posInt(perDay, 0);
    if (!injCount || !perDayCount) return setError(tr("errCount"));
    const start = moment(startDate, "YYYY-MM-DD", true);
    if (!start.isValid()) return setError(tr("errDate"));

    // last day = start + ceil(injections / per_day) - 1 (same semantics as the farm's excel)
    const end = start
      .clone()
      .add(Math.ceil(injCount / perDayCount) - 1, "days");

    // drug label: "RIMADYL-18CC" for injections (append CC if missing), plain name otherwise
    const doseVal = String(dose || "").trim() || String(drug.dose || "").trim();
    const drugLabel = drugLabelFor(drug, method, doseVal);

    // a day that already exists for the same cow + drug + date is never
    // created a second time
    const d10 = (v) => (v ? String(v).slice(0, 10) : "");
    const existing = await farmData.filter("InjectionTask", {
      cow_number: cow,
      drug: drugLabel,
      treatment_type: method,
    });
    const taken = new Set((existing || []).map((t) => d10(t.injection_date)));

    const discardDays = posInt(drug.milk_discard_days, 0);
    const discardUntil = discardDays
      ? end.clone().add(discardDays, "days").format("YYYY-MM-DD")
      : null;
    const milkOk = discardUntil
      ? moment(discardUntil).add(1, "day").format("YYYY-MM-DD")
      : null;

    // images taken from the catalogs, so manual cards look like the synced ones
    const imageUrl = drug.info_url || null;
    const methodImageUrl = methodIcons[method] || null;

    const records = [];
    for (let d = start.clone(); d.isSameOrBefore(end); d.add(1, "day")) {
      if (taken.has(d.format("YYYY-MM-DD"))) continue;
      records.push({
        injection_date: d.format("YYYY-MM-DD"),
        section: "treatment",
        cow_number: cow,
        drug: drugLabel,
        treatment_type: method,
        reason,
        reason_noa_code: reasonMeta.code,
        reason_noa_name: reasonMeta.name,
        reason_leg: reasonMeta.leg,
        reason_note: String(note || "").trim() || null,
        source: "manual",
        dose: doseVal,
        start_date: start.format("YYYY-MM-DD"),
        end_date: end.format("YYYY-MM-DD"),
        times_per_day: String(perDayCount),
        milk_discard_required: discardDays > 0,
        milk_discard_until: discardUntil,
        milk_ok_date: milkOk,
        ...(imageUrl ? { image_url: imageUrl } : {}),
        ...(methodImageUrl ? { method_image_url: methodImageUrl } : {}),
      });
    }

    if (records.length === 0) {
      setWarn(inDeviceLang(AT.dupTreatment));
      return;
    }

    setSaving(true);
    try {
      await farmData.bulkCreate("InjectionTask", records);
      toast({ description: inDeviceLang(AT.successToast).replace("{n}", String(records.length)) });
      onOpenChange(false);
      onSaved?.();
    } catch (e) {
      console.error("Failed to save treatment", e);
      setError(tr("errSave"));
    } finally {
      setSaving(false);
    }
  };

  const selectedDrug = drugs.find((x) => x.id === drugId);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        dir={rtl ? "rtl" : "ltr"}
        className="max-w-[92vw] sm:max-w-sm max-h-[88vh] overflow-y-auto p-3 gap-2 [&>button.opacity-70]:hidden"
      >
        <DialogClose
          aria-label={tr("close")}
          className="absolute top-2 left-2 rounded-full border flex items-center justify-center transition active:scale-95"
          style={{ width: 44, height: 44, backgroundColor: "#ffffff", borderColor: "#cbd5e1", color: "#334155" }}
        >
          <X className="w-6 h-6" strokeWidth={2.5} />
        </DialogClose>

        <DialogTitle className="sr-only">{AT.title.he}</DialogTitle>
        <div
          className={`font-bold text-sm leading-tight ${rtl ? "text-right pr-12" : "text-left pl-12"}`}
          style={{ fontFamily: "var(--font-heading)" }}
        >
          <TrilingualText stack t={AT.title} />
        </div>

        <div className="space-y-2.5">
          {/* cow — searchable select from AllowedCow only */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={AT.cow} /> *</Label>
            <CowPicker cows={cows} value={cow} onChange={setCow} rtl={rtl} />
            {cow && !cowValid && (
              <div className="text-[0.6875rem] font-bold leading-tight" style={{ color: "#dc2626" }}>
                {tr("errCowMissing")}
              </div>
            )}
          </div>

          {/* drug — searchable picker, each row shows the catalog image */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={T.drug} /> *</Label>
            <DrugPicker drugs={drugs} value={drugId} onSelect={onDrugChange} rtl={rtl} />
          </div>

          {/* method — defaults from the chosen drug */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={AT.method} /> *</Label>
            <Select value={method} onValueChange={setMethod} dir={rtl ? "rtl" : "ltr"}>
              <SelectTrigger className="w-full min-h-11 rounded-lg text-sm font-semibold" style={inputStyle}>
                <SelectValue placeholder={<span className="text-[0.6875rem] font-semibold leading-tight"><TrilingualText stack t={AT.chooseMethod} /></span>} />
              </SelectTrigger>
              <SelectContent dir={rtl ? "rtl" : "ltr"} position="popper" className="max-h-64">
                {methodOptions.map((m) => (
                  <SelectItem key={m} value={m} className="text-sm font-semibold">
                    {m}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>

          {/* reason — required; quick chips, or a real diagnosis from Noa */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={AT.reason} /> *</Label>
            <div className="flex flex-wrap gap-1.5">
              {REASONS.map((r) => {
                const active = reason === r.he;
                return (
                  <button
                    key={r.he}
                    type="button"
                    onClick={() => {
                      setReason(r.he);
                      setError("");
                    }}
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

            {/* lameness — leg choice decides the Noa code */}
            {reason === "צליעה" && (
              <div className="space-y-1 pt-1">
                <span className="text-[0.6875rem] font-bold leading-tight" style={{ color: "#475569" }}>
                  {inDeviceLang(AT.whichLeg, lang)}
                </span>
                <div className="flex flex-wrap gap-1.5">
                  {LEGS.map((l) => {
                    const active = leg === l.id;
                    return (
                      <button
                        key={l.id}
                        type="button"
                        onClick={() => setLeg(l.id)}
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
              </div>
            )}

            {/* other — must pick a code from Noa's list, never free text */}
            {reason === "אחר" && (
              <div className="space-y-1 pt-1">
                <NoaDiagnosisPicker
                  diagnoses={diagnoses}
                  value={diag}
                  onSelect={(d) => {
                    setDiag(d);
                    setError("");
                  }}
                  rtl={rtl}
                  placeholder={inDeviceLang(AT.chooseDiagnosis, lang)}
                  searchPlaceholder={inDeviceLang(AT.searchDiagnosis, lang)}
                  emptyText={inDeviceLang(AT.noDiagnosis, lang)}
                />
              </div>
            )}

            {reason && (
              <div className="pt-1">
                <input
                  type="text"
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={inDeviceLang(AT.noteLabel, lang)}
                  className="w-full rounded-lg border px-3 h-10 text-sm font-semibold"
                  style={inputStyle}
                />
              </div>
            )}
          </div>

          {/* dose — prefilled from the drug catalog, editable */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={T.dose} /></Label>
            <input
              type="text"
              value={dose}
              onChange={(e) => setDose(e.target.value)}
              className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
              style={inputStyle}
            />
          </div>

          {/* start date */}
          <div className="space-y-1">
            <Label><TrilingualText stack t={AT.startDate} /> *</Label>
            <input
              type="date"
              value={startDate}
              onChange={(e) => setStartDate(e.target.value)}
              className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
              style={inputStyle}
            />
          </div>

          {/* injections + times per day */}
          <div className="grid grid-cols-2 gap-2">
            <div className="space-y-1">
              <Label><TrilingualText stack t={AT.injectionsCount} /></Label>
              <input
                type="number"
                min={1}
                inputMode="numeric"
                value={injections}
                onChange={(e) => setInjections(e.target.value)}
                className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                style={inputStyle}
              />
            </div>
            <div className="space-y-1">
              <Label><TrilingualText stack t={T.timesPerDay} /></Label>
              <input
                type="number"
                min={1}
                inputMode="numeric"
                value={perDay}
                onChange={(e) => setPerDay(e.target.value)}
                className="w-full rounded-lg border px-3 h-11 text-sm font-semibold"
                style={inputStyle}
              />
            </div>
          </div>

          {/* calculated summary */}
          {selectedDrug && (
            <div
              className="rounded-lg border px-3 py-2 text-xs leading-relaxed"
              style={{ backgroundColor: "#EFF4FA", borderColor: "#B6C7DE", color: "#1B365D" }}
            >
              <div className="font-bold" style={{ fontFamily: "var(--font-heading)" }}>
                {drugLabelFor(selectedDrug, method, dose)} · {dose || selectedDrug.dose}
              </div>
              {posInt(selectedDrug.milk_discard_days, 0) > 0 && (
                <div>{inDeviceLang(AT.milkDiscardInfo).replace("{n}", String(posInt(selectedDrug.milk_discard_days)))}</div>
              )}
              {selectedDrug.allowed_pregnant && (
                <div>{inDeviceLang(AT.allowedPregnant)}: {selectedDrug.allowed_pregnant}</div>
              )}
            </div>
          )}

          {warn && (
            <div
              className="rounded-lg border-2 px-3 py-3 text-center animate-pulse"
              style={{ color: "#b45309", backgroundColor: "#fef3c7", borderColor: "#f59e0b" }}
            >
              <div className="text-base font-extrabold leading-snug text-center" style={{ fontFamily: "var(--font-heading)" }}>
                {inDeviceLang(AT.dupWarnTitle)}
              </div>
              <div className="text-sm font-bold leading-snug text-center mt-1">
                {warn}
              </div>
            </div>
          )}

          {error && (
            <div
              className={`text-xs font-bold ${rtl ? "text-right" : "text-left"}`}
              style={{ color: "#dc2626" }}
            >
              {error}
            </div>
          )}

          <button
            type="button"
            onClick={save}
            disabled={saving || (cow !== "" && !cowValid)}
            className="w-full h-12 rounded-lg font-bold text-white text-sm transition active:scale-[0.98] disabled:opacity-60"
            style={{ backgroundColor: "#2B4C7E", fontFamily: "var(--font-heading)" }}
          >
            {saving ? <TrilingualText stack t={AT.saving} /> : <TrilingualText stack t={AT.save} />}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Label({ children }) {
  return (
    <span className="text-[0.6875rem] font-bold leading-tight" style={{ color: "#475569" }}>
      {children}
    </span>
  );
}