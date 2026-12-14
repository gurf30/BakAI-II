import React from "react";
import TrilingualText from "./TrilingualText";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

// The permanent, non-closable forbidden-injection banner — shown at the top of
// the home page while any task with pregnant_warning=true exists today/tomorrow.
export default function PregnantBanner({ tasks }) {
  const { lang } = useLang();
  const cowNumbers = [...new Set(tasks.map((t) => String(t.cow_number ?? "").trim()).filter(Boolean))];

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="sticky top-0 z-50 px-2 pt-2"
      style={{ backgroundColor: "#f8fafc" }}
    >
      <div
        className="rounded-xl border-4 p-2 shadow-lg"
        style={{ backgroundColor: "#C80000", borderColor: "#7f0000" }}
      >
        <div className="flex items-center gap-2">
          <span aria-hidden="true" className="text-[2rem] leading-none shrink-0">
            ⚠️
          </span>
          <div className="text-white font-extrabold text-[1rem] leading-tight" style={{ fontFamily: "var(--font-heading)" }}>
            <TrilingualText t={T.pregnantBanner} />
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1 mt-1.5">
          <span className="text-[0.6875rem] font-bold" style={{ color: "rgba(255,255,255,0.9)" }}>
            <TrilingualText t={T.cowsLabel} />:
          </span>
          {cowNumbers.map((n) => (
            <span
              key={n}
              dir="ltr"
              className="rounded-md px-2 py-0.5 text-[0.8125rem] font-extrabold"
              style={{ backgroundColor: "rgba(255,255,255,0.22)", color: "#ffffff" }}
            >
              {n}
            </span>
          ))}
        </div>
      </div>
    </div>
  );
}