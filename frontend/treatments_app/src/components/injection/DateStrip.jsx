import React, { useEffect, useRef } from "react";
import moment from "moment";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

const WEEKDAYS = {
  he: ["א", "ב", "ג", "ד", "ה", "ו", "ש"],
  en: ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"],
  th: ["อา", "จ", "อ", "พ", "พฤ", "ศ", "ส"],
  ml: ["ഞ", "തി", "ചൊ", "ബു", "വ്യ", "വെ", "ശ"],
};

export default function DateStrip({ selectedDate, onChange }) {
  const { lang } = useLang();
  const weekdayNames = WEEKDAYS[lang] || WEEKDAYS.he;
  const today = moment().format("YYYY-MM-DD");
  const todayRef = useRef(null);
  const scrollerRef = useRef(null);
  const chipRefs = useRef({});
  const rtl = isRtlLang(lang);

  // 15 days back and 15 days forward around today
  const days = Array.from({ length: 31 }, (_, i) => {
    const m = moment().add(i - 15, "days");
    return {
      date: m.format("YYYY-MM-DD"),
      weekday: weekdayNames[m.day()],
      label: m.format("D/M"),
      isToday: m.isSame(today, "day"),
      isPast: m.isBefore(today, "day"),
    };
  });

  useEffect(() => {
    // center today in the strip (direction-agnostic)
    todayRef.current?.scrollIntoView({ inline: "center", block: "nearest" });
  }, []);

  // Scrolls half a screen towards earlier (-7) or later (+7) days.
  const scrollByDays = (delta) => {
    const sc = scrollerRef.current;
    if (!sc) return;
    const center = sc.getBoundingClientRect().left + sc.clientWidth / 2;
    let anchor = null;
    let bestDist = Infinity;
    days.forEach((d) => {
      const el = chipRefs.current[d.date];
      if (!el) return;
      const r = el.getBoundingClientRect();
      const dist = Math.abs(r.left + r.width / 2 - center);
      if (dist < bestDist) {
        bestDist = dist;
        anchor = d.date;
      }
    });
    const idx = days.findIndex((d) => d.date === anchor);
    if (idx < 0) return;
    const next = days[Math.min(days.length - 1, Math.max(0, idx + delta))];
    chipRefs.current[next.date]?.scrollIntoView({
      behavior: "smooth",
      inline: "center",
      block: "nearest",
    });
  };

  const arrowClass =
    "shrink-0 flex items-center justify-center border-2 rounded-lg mx-1 active:scale-95 transition";
  const arrowStyle = {
    width: 28,
    height: 34,
    backgroundColor: "#ffffff",
    borderColor: "#cbd5e1",
    color: "#1B365D",
  };

  return (
    <div
      dir={rtl ? "rtl" : "ltr"}
      className="flex items-center shrink-0"
      style={{ backgroundColor: "#ffffff", borderBottom: "2px solid #cbd5e1" }}
    >
      {/* earlier days */}
      <button
        type="button"
        onClick={() => scrollByDays(-7)}
        aria-label="ימים קודמים"
        className={arrowClass}
        style={arrowStyle}
      >
        {rtl ? (
          <ChevronRight className="w-4 h-4" strokeWidth={3} />
        ) : (
          <ChevronLeft className="w-4 h-4" strokeWidth={3} />
        )}
      </button>

      <div
        ref={scrollerRef}
        className="px-1 py-1.5 flex items-center gap-1.5 overflow-x-auto flex-1 no-scrollbar"
      >
        {days.map((d) => {
          const active = d.date === selectedDate;
          return (
            <button
              key={d.date}
              ref={(el) => {
                chipRefs.current[d.date] = el;
                if (d.isToday) todayRef.current = el;
              }}
              type="button"
              onClick={() => onChange(d.date)}
              className="flex flex-col items-center justify-center rounded-lg border-2 py-1 px-2 active:scale-95 transition shrink-0"
              style={{
                minWidth: 48,
                borderColor: active ? "#1B365D" : "#cbd5e1",
                backgroundColor: active ? "#1B365D" : "#f8fafc",
                opacity: d.isPast && !active ? 0.55 : 1,
              }}
            >
              <span
                className="text-sm font-bold leading-none"
                style={{
                  color: active ? "#ffffff" : d.isPast ? "#94a3b8" : "#1B365D",
                  fontFamily: "var(--font-heading)",
                }}
              >
                {d.weekday}
              </span>
              <span
                className="text-[0.625rem] font-semibold leading-none mt-0.5"
                style={{ color: active ? "#a7f3d0" : d.isPast ? "#94a3b8" : "#475569" }}
              >
                {d.label}
              </span>
            </button>
          );
        })}
      </div>

      {/* later days */}
      <button
        type="button"
        onClick={() => scrollByDays(7)}
        aria-label="ימים הבאים"
        className={arrowClass}
        style={arrowStyle}
      >
        {rtl ? (
          <ChevronLeft className="w-4 h-4" strokeWidth={3} />
        ) : (
          <ChevronRight className="w-4 h-4" strokeWidth={3} />
        )}
      </button>
    </div>
  );
}