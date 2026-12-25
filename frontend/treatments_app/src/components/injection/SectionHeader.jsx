import React from "react";
import TrilingualText from "./TrilingualText";

export default function SectionHeader({ t, count }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <h2
        className="font-bold text-sm leading-tight"
        style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}
      >
        <TrilingualText stack t={t} />
      </h2>
      <span
        className="shrink-0 text-xs font-bold px-2 py-0.5 rounded-md"
        style={{ backgroundColor: "#e2e8f0", color: "#0f172a" }}
      >
        {count}
      </span>
    </div>
  );
}