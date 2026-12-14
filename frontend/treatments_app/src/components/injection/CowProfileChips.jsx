import React from "react";
import { CS } from "@/lib/cowSummaryTranslations";
import { useLang } from "@/lib/LanguageContext";

const has = (v) => v !== null && v !== undefined && v !== "";

// Group / lactation / days in milk / reproduction status of the cow.
export default function CowProfileChips({ profile }) {
  const { lang } = useLang();
  const label = (t) => t[lang] || t.he;
  const chips = [
    has(profile.group) && `${label(CS.group)}: ${profile.group}`,
    has(profile.lactation) && `${label(CS.lactation)}: ${profile.lactation}`,
    has(profile.daysInMilk) && `${label(CS.daysInMilk)}: ${profile.daysInMilk}`,
    has(profile.status) && profile.status,
  ].filter(Boolean);

  if (chips.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1 mt-2">
      {chips.map((c) => (
        <span
          key={c}
          className="rounded-full px-2 py-0.5 text-[0.6875rem] font-bold"
          style={{ backgroundColor: "#e0f2f1", color: "#004d40" }}
        >
          {c}
        </span>
      ))}
    </div>
  );
}