import React from "react";
import { Building2, UserCheck, Monitor } from "lucide-react";
import { useFarm } from "@/lib/FarmContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { useLang } from "@/lib/LanguageContext";
import { isRtlLang } from "@/lib/injectionTranslations";
import AdminFarmSwitcher from "@/components/bakai/AdminFarmSwitcher";

export default function FarmChip() {
  const { farmId, farmLabel } = useFarm();
  const { adminMode, userLabel, isAdmin } = useAccessGate();
  const { lang } = useLang();

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="flex flex-wrap items-center justify-between gap-2 px-2 py-1"
      style={{ borderTop: "1px solid rgba(255,255,255,0.18)" }}
    >
      <div className="flex flex-wrap items-center gap-2">
        {adminMode ? (
          <AdminFarmSwitcher farmLabel={farmLabel} />
        ) : (
          <span
            dir="ltr"
            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap"
            style={{ backgroundColor: "rgba(255,255,255,0.14)", color: "#ffffff" }}
          >
            <Building2 className="w-3 h-3 shrink-0" strokeWidth={2.5} />
            {farmLabel}
          </span>
        )}
        {userLabel && (
          <span
            translate="no"
            className="notranslate inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap"
            style={{ backgroundColor: "#2B4C7E", color: "#ffffff", border: "1px solid rgba(255,255,255,0.22)" }}
          >
            <UserCheck className="w-3 h-3 shrink-0" strokeWidth={2.5} />
            {userLabel}
          </span>
        )}
      </div>

      {isAdmin && (
        <a
          href={`/app/treatments/manage?farm=${encodeURIComponent(farmId)}`}
          className="hidden lg:inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-[0.6875rem] font-bold leading-none whitespace-nowrap transition hover:opacity-90"
          style={{ backgroundColor: "#fef3c7", color: "#92400e" }}
        >
          <Monitor className="w-3 h-3 shrink-0" strokeWidth={2.5} />
          מסך ניהול מלא (מחשב)
        </a>
      )}
    </div>
  );
}