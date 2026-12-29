import React from "react";
import { ChevronLeft, ChevronRight, Printer } from "lucide-react";
import { GT } from "@/lib/ganttTranslations";

// 14 days opens the chart; 8 and 21 stay one tap away
const RANGES = [8, 14, 21];

const chipStyle = (active) => ({
  height: 34,
  paddingInline: 10,
  borderRadius: 8,
  backgroundColor: active ? "#1B365D" : "#E7EEF6",
  color: active ? "#ffffff" : "#1B365D",
  border: active ? "1px solid #1B365D" : "1px solid #D6DFEA",
  fontWeight: 700,
  fontSize: "0.8125rem",
});

export default function GanttControls({
  lang,
  rtl,
  days,
  onDays,
  onShift,
  onToday,
  query,
  onQuery,
  onPrint,
}) {
  const PrevIcon = rtl ? ChevronRight : ChevronLeft;
  const NextIcon = rtl ? ChevronLeft : ChevronRight;

  return (
    <div className="no-print flex flex-wrap items-center gap-1.5 p-2">
      <button
        type="button"
        onClick={() => onShift(-1)}
        style={chipStyle(false)}
        title={GT.prevDay[lang] || GT.prevDay.he}
      >
        <PrevIcon className="w-4 h-4" />
      </button>
      <button type="button" onClick={onToday} style={chipStyle(false)}>
        {GT.today[lang] || GT.today.he}
      </button>
      <button
        type="button"
        onClick={() => onShift(1)}
        style={chipStyle(false)}
        title={GT.nextDay[lang] || GT.nextDay.he}
      >
        <NextIcon className="w-4 h-4" />
      </button>

      <div className="flex items-center gap-1">
        {RANGES.map((r) => (
          <button
            key={r}
            type="button"
            onClick={() => onDays(r)}
            style={chipStyle(days === r)}
          >
            {r}
            <span className="font-normal"> {GT.days[lang] || GT.days.he}</span>
          </button>
        ))}
      </div>

      <input
        type="search"
        inputMode="numeric"
        value={query}
        onChange={(e) => onQuery(e.target.value)}
        placeholder={GT.searchCow[lang] || GT.searchCow.he}
        className="rounded-lg border px-2 font-bold"
        style={{ height: 34, width: 130, fontSize: "0.8125rem", color: "#0f172a", borderColor: "#cbd5e1" }}
      />

      <button
        type="button"
        onClick={onPrint}
        className="flex items-center gap-1"
        style={{ ...chipStyle(true), paddingInline: 12 }}
      >
        <Printer className="w-4 h-4" />
        {GT.print[lang] || GT.print.he}
      </button>
    </div>
  );
}