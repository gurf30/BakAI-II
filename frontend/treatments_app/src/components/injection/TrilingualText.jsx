import React from "react";
import { useLang } from "@/lib/LanguageContext";

// Renders the label in the app's selected language only (floating language bar).
// The old `stack` prop is accepted for compatibility and ignored.
export default function TrilingualText({ t, stack }) {
  const { lang } = useLang();
  return <span>{t[lang] || t.he}</span>;
}