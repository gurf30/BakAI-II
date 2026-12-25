import React from "react";
import { Dialog, DialogContent, DialogClose, DialogTitle } from "@/components/ui/dialog";
import { ExternalLink, X } from "lucide-react";
import { CS } from "@/lib/cowSummaryTranslations";
import { isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import { getFarmId } from "@/lib/farm";

// Official BakAI-II Cow Card popup window — renders the unified standalone/embeddable
// /app/cowcard/ application inside a floating modal so every app shows the exact same
// official card with mode-specific focus.
export default function CowInfoDialog({ cowNumber, open, onOpenChange }) {
  const { lang } = useLang();
  const rtl = isRtlLang(lang);
  const farmId = getFarmId();
  const cowStr = String(cowNumber || "").trim();
  const cardUrl = cowStr
    ? `/app/cowcard/?cow=${encodeURIComponent(cowStr)}&farm=${encodeURIComponent(farmId)}&mode=treatments&embed=1`
    : "";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        dir={rtl ? "rtl" : "ltr"}
        className="max-w-[96vw] sm:max-w-3xl w-full h-[88vh] p-0 gap-0 overflow-hidden flex flex-col [&>button.opacity-70]:hidden"
      >
        <div
          className="flex items-center justify-between px-3 py-2 border-b shrink-0"
          style={{ background: "linear-gradient(135deg, #1B365D, #2B4C7E)", color: "#ffffff", borderColor: "#2B4C7E" }}
        >
          <div className="flex items-center gap-2">
            <img src="/app/cowcard/icon.png" alt="BakAI-II" className="w-7 h-7 rounded-md bg-white p-0.5 object-cover" />
            <DialogTitle className="text-sm sm:text-base font-bold text-white" style={{ fontFamily: "var(--font-heading)" }}>
              {CS.title[lang] || CS.title.he} · #{cowStr}
            </DialogTitle>
          </div>
          <div className="flex items-center gap-1.5">
            {cowStr && (
              <a
                href={`/app/cowcard/?cow=${encodeURIComponent(cowStr)}&farm=${encodeURIComponent(farmId)}&mode=treatments`}
                target="_blank"
                rel="noopener noreferrer"
                className="rounded-lg border border-white/30 bg-white/15 hover:bg-white/25 px-2.5 py-1.5 text-xs font-bold text-white flex items-center gap-1"
              >
                <ExternalLink className="w-3.5 h-3.5" />
                <span>פתח בכרטיסייה</span>
              </a>
            )}
            <DialogClose
              aria-label="סגור"
              className="rounded-lg border border-white/30 bg-white/15 hover:bg-white/25 w-8 h-8 flex items-center justify-center text-white"
            >
              <X className="w-5 h-5" strokeWidth={2.5} />
            </DialogClose>
          </div>
        </div>

        <div className="flex-1 w-full bg-slate-50 overflow-hidden">
          {open && cardUrl ? (
            <iframe
              key={cardUrl}
              src={cardUrl}
              title={`כרטיס פרה ${cowStr}`}
              className="w-full h-full border-0"
            />
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}