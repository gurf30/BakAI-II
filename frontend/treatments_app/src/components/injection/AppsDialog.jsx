import React from "react";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Syringe, Stethoscope, PawPrint, Milk, Dna, LayoutGrid, IdCard } from "lucide-react";
import { FARM_APPS } from "@/lib/farmApps";
import { useLang } from "@/lib/LanguageContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";

const ICONS = {
  syringe: Syringe,
  stethoscope: Stethoscope,
  "paw-print": PawPrint,
  milk: Milk,
  dna: Dna,
  "layout-grid": LayoutGrid,
  "id-card": IdCard,
};

export default function AppsDialog({ open, onOpenChange }) {
  const { lang } = useLang();
  const { isAdmin } = useAccessGate();
  const rtl = isRtlLang(lang);
  const apps = FARM_APPS.filter((a) => isAdmin || a.workerAllowed);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent dir={rtl ? "rtl" : "ltr"} className="max-w-[92vw] sm:max-w-md p-3 gap-2">
        <DialogTitle className="text-base font-bold" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
          {T.appsTitle[lang] || T.appsTitle.he}
        </DialogTitle>

        <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
          {apps.map((app) => {
            const Icon = ICONS[app.icon] || Syringe;
            const name = typeof app.name === "string" ? app.name : app.name[lang] || app.name.he;
            const isCurrent = app.url === "/app/treatments/";
            const inner = (
              <>
                <span className="flex items-center justify-center rounded-full shrink-0" style={{ width: 48, height: 48, backgroundColor: "#EFF4FA" }}>
                  <Icon className="w-6 h-6" style={{ color: "#1B365D" }} />
                </span>
                <span className="text-[0.8125rem] font-bold text-center leading-tight" style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}>
                  {name}
                </span>
                {isCurrent && (
                  <span className="rounded-full px-2 py-0.5 text-[0.625rem] font-bold" style={{ backgroundColor: "#EFF4FA", color: "#1B365D" }}>
                    {T.youAreHere[lang] || T.youAreHere.he}
                  </span>
                )}
              </>
            );
            if (isCurrent) {
              return (
                <div key={app.url} className="flex flex-col items-center gap-1.5 rounded-xl border-2 p-3" style={{ borderColor: "#2563EB", backgroundColor: "#f8fafc" }}>
                  {inner}
                </div>
              );
            }
            return (
              <a
                key={app.url}
                href={app.url}
                onClick={() => onOpenChange(false)}
                className="flex flex-col items-center gap-1.5 rounded-xl border p-3 transition hover:bg-slate-50 active:scale-95"
                style={{ borderColor: "#e2e8f0", backgroundColor: "#ffffff" }}
              >
                {inner}
              </a>
            );
          })}
        </div>
      </DialogContent>
    </Dialog>
  );
}
