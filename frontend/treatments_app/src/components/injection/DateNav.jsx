import React from "react";
import { ChevronRight, ChevronLeft } from "lucide-react";
import moment from "moment";
import TrilingualText from "./TrilingualText";
import { T } from "@/lib/injectionTranslations";

export default function DateNav({ date, onChange, maxDate }) {
  const isMax = date >= maxDate;
  const shift = (delta) => {
    const d = moment(date).add(delta, "days").format("YYYY-MM-DD");
    if (d > maxDate) return;
    onChange(d);
  };

  return (
    <div
      dir="rtl"
      className="px-2 py-1.5 flex items-center justify-between gap-2 shrink-0"
      style={{ backgroundColor: "#ffffff", borderBottom: "2px solid #cbd5e1" }}
    >
      <button
        type="button"
        onClick={() => shift(-1)}
        aria-label="יום קודם"
        className="flex items-center justify-center rounded-lg border-2 active:scale-95 transition"
        style={{ width: 40, height: 40, borderColor: "#cbd5e1", backgroundColor: "#f8fafc", color: "#1B365D" }}
      >
        <ChevronRight className="w-5 h-5" strokeWidth={2.5} />
      </button>

      <div className="flex flex-col items-center min-w-0">
        <span className="text-[0.625rem] font-medium leading-none" style={{ color: "#64748b" }}>
          <TrilingualText t={T.date} />
        </span>
        <input
          type="date"
          value={date}
          max={maxDate}
          onChange={(e) => e.target.value && onChange(e.target.value)}
          className="text-center text-sm font-bold bg-transparent outline-none leading-tight"
          style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
        />
      </div>

      <button
        type="button"
        onClick={() => shift(1)}
        disabled={isMax}
        aria-label="יום הבא"
        className="flex items-center justify-center rounded-lg border-2 active:scale-95 transition disabled:opacity-40"
        style={{
          width: 40,
          height: 40,
          borderColor: "#cbd5e1",
          backgroundColor: "#f8fafc",
          color: "#1B365D",
          cursor: isMax ? "not-allowed" : "pointer",
        }}
      >
        <ChevronLeft className="w-5 h-5" strokeWidth={2.5} />
      </button>
    </div>
  );
}