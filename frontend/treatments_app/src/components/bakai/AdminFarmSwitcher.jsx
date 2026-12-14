import React, { useState } from "react";
import { Building2, ArrowLeftRight, ShieldCheck } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useFarm } from "@/lib/FarmContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { useLang } from "@/lib/LanguageContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { FARMS } from "@/lib/farm";
import { setActiveFarm } from "@/lib/bakaiLogin";

// Shown only while admin mode is on: the farm name itself opens the switcher,
// and a visible "החלף רפת" button sits next to it.
export default function AdminFarmSwitcher({ farmLabel }) {
  const { farmId } = useFarm();
  const { adminMode } = useAccessGate();
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [farm, setFarm] = useState("");

  const g = T.gate;
  const tx = (key) => g[key][lang] || g[key].he;
  const rtl = isRtlLang(lang);

  if (!adminMode) return null;

  const go = (target) => {
    const value = String(target || "").trim();
    if (!/^\d{5,7}$/.test(value)) return;
    setActiveFarm(value);
    const url = new URL(window.location.href);
    url.searchParams.set("farm", value);
    window.location.assign(url.toString());
  };

  const options = Object.entries(FARMS).filter(([id]) => id !== farmId);

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title={tx("switchFarm")}
        dir="ltr"
        className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap transition active:scale-95"
        style={{ backgroundColor: "rgba(255,255,255,0.14)", color: "#ffffff" }}
      >
        <Building2 className="w-3 h-3 shrink-0" strokeWidth={2.5} />
        {farmLabel}
      </button>

      <button
        type="button"
        onClick={() => setOpen(true)}
        className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap transition active:scale-95"
        style={{ backgroundColor: "#10b981", color: "#000000" }}
      >
        <ArrowLeftRight className="w-3 h-3 shrink-0" strokeWidth={2.5} />
        {tx("switchFarm")}
      </button>

      <span
        className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap"
        style={{ backgroundColor: "#fef3c7", color: "#92400e", border: "1px solid #f59e0b" }}
      >
        <ShieldCheck className="w-3 h-3 shrink-0" strokeWidth={2.5} />
        {tx("adminOn")}
      </span>

      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent dir={rtl ? "rtl" : "ltr"} className="max-w-sm">
          <DialogHeader>
            <DialogTitle style={{ fontFamily: "var(--font-heading)" }}>
              {tx("switchFarmTitle")}
            </DialogTitle>
            <DialogDescription>{tx("switchFarmInstruction")}</DialogDescription>
          </DialogHeader>

          <div className="space-y-3">
            <input
              type="text"
              inputMode="numeric"
              value={farm}
              onChange={(e) => setFarm(e.target.value.replace(/\D/g, "").slice(0, 7))}
              placeholder={tx("farmPlaceholder")}
              aria-label={tx("farmNumber")}
              className="w-full h-12 rounded-lg border-2 border-gray-200 px-3 text-lg font-bold focus:border-brand focus:outline-none"
              style={{ fontFamily: "var(--font-heading)" }}
            />

            {options.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {options.map(([id, name]) => (
                  <button
                    key={id}
                    type="button"
                    onClick={() => go(id)}
                    className="rounded-lg border px-2 py-1 text-[0.8125rem] font-bold transition active:scale-95"
                    style={{ borderColor: "#e5e7eb", color: "#1f2937" }}
                  >
                    {name}
                  </button>
                ))}
              </div>
            )}

            <div className="flex gap-2">
              <button
                type="button"
                onClick={() => go(farm)}
                disabled={!/^\d{5,7}$/.test(farm)}
                className="flex-1 h-12 rounded-lg font-bold text-[0.9375rem] transition active:scale-[0.98] disabled:opacity-60"
                style={{ backgroundColor: "#10b981", color: "#000000", fontFamily: "var(--font-heading)" }}
              >
                {tx("goToFarm")}
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="h-12 px-4 rounded-lg font-bold text-[0.9375rem] border"
                style={{ borderColor: "#e5e7eb", color: "#6b7280" }}
              >
                {tx("cancel")}
              </button>
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}