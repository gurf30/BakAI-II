import React from "react";
import { Plus } from "lucide-react";
import { AT } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

// G-Standard floating "+" button — bottom-left corner, always green and active.
export default function AddTreatmentFab({ onClick }) {
  const { lang } = useLang();
  const title = AT.title[lang] || AT.title.he;
  return (
    <button
      type="button"
      onClick={onClick}
      aria-label={title}
      title={title}
      className="no-print fixed z-50 flex items-center justify-center rounded-full shadow-lg transition active:scale-95"
      style={{
        bottom: 16,
        left: 16,
        width: 52,
        height: 52,
        backgroundColor: "#2563EB",
        color: "#ffffff",
      }}
    >
      <Plus className="w-6 h-6" strokeWidth={3} />
    </button>
  );
}