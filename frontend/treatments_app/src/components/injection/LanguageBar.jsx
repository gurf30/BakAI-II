import React from "react";
import { Globe } from "lucide-react";
import { useLang } from "@/lib/LanguageContext";

export const LANGS = [
  { code: "he", label: "עב" },
  { code: "en", label: "EN" },
  { code: "th", label: "ไท" },
  { code: "ml", label: "ML" },
];

// The app's fixed 4-language bar — the same control on every screen
// (header and access gate). No dropdown: all four languages stay visible.
export default function LanguageBar() {
  const { lang, setLang } = useLang();

  return (
    <div className="shrink-0 flex items-center gap-0.5">
      <Globe className="w-3.5 h-3.5 mx-0.5" style={{ color: "#a7f3d0" }} />
      {LANGS.map((o) => (
        <button
          key={o.code}
          type="button"
          onClick={() => setLang(o.code)}
          aria-label={o.code}
          className="rounded-md px-1.5 py-1 text-[0.6875rem] font-bold leading-none transition active:scale-95"
          style={
            lang === o.code
              ? { backgroundColor: "#e0f2f1", color: "#004d40" }
              : { backgroundColor: "rgba(255,255,255,0.12)", color: "#ffffff" }
          }
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}