import React from "react";
import { Moon, Sun } from "lucide-react";

// Morning or evening — a small sun or moon.
export default function TimeGlyph({ time, color = "#ffffff", size = 8 }) {
  if (!time) return null;
  const evening = time === "evening";
  const Icon = evening ? Moon : Sun;
  const tint = color === "auto" ? (evening ? "#4338ca" : "#b45309") : color;
  return (
    <span
      className="inline-flex shrink-0"
      title={evening ? "ערב / Evening" : "בוקר / Morning"}
      aria-hidden="true"
    >
      <Icon size={size} strokeWidth={2.5} color={tint} />
    </span>
  );
}