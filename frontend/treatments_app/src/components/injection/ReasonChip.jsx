import React from "react";
import { Stethoscope } from "lucide-react";

// Small chip with the treatment reason in words ("צליעה א\"י") — the Noa
// diagnosis code is not shown. Imported (excel) treatments carry no reason,
// so nothing is rendered for them.
export default function ReasonChip({ task, dark = false }) {
  const name = task?.reason_noa_name || task?.reason;
  if (!name) return null;
  return (
    <span
      className="shrink-0 inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 border"
      style={
        dark
          ? { backgroundColor: "rgba(255,255,255,0.18)", borderColor: "rgba(255,255,255,0.5)" }
          : { backgroundColor: "#eef2ff", borderColor: "#c7d2fe" }
      }
    >
      <Stethoscope
        className="w-2.5 h-2.5 shrink-0"
        style={{ color: dark ? "#ffffff" : "#4338ca" }}
        strokeWidth={2.5}
      />
      <span
        className="text-[0.5625rem] font-bold leading-none whitespace-nowrap"
        style={{ color: dark ? "#ffffff" : "#3730a3" }}
      >
        {name}
      </span>
    </span>
  );
}