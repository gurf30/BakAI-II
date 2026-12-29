import React, { useRef, useState, useEffect } from "react";

const KEY = "bakai_font_size";
const SCALES = [1, 1.12, 1.25];
const LABELS = ["גודל תווים רגיל", "מוגדל", "גדול מאוד"];
const LETTER_SIZES = [13, 15, 17];

// Bakai standard 37 — one shared font-size control, identical in every Bakai app.
// Writes a single CSS variable (--bakai-font-scale) on <html>, saved under the
// shared localStorage key so the choice follows the user between apps.
export default function FontSizeControl() {
  const [idx, setIdx] = useState(() => {
    let saved = 1;
    try {
      saved = Number(localStorage.getItem(KEY) ?? 1);
    } catch (e) {}
    return saved === 0 || saved === 1 || saved === 2 ? saved : 1;
  });
  const refs = useRef([]);

  useEffect(() => {
    document.documentElement.style.setProperty("--bakai-font-scale", SCALES[idx]);
    try {
      localStorage.setItem(KEY, String(idx));
    } catch (e) {}
  }, [idx]);

  const onKeyDown = (e) => {
    let next = null;
    if (e.key === "ArrowRight" || e.key === "ArrowDown") next = (idx + 1) % SCALES.length;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp")
      next = (idx - 1 + SCALES.length) % SCALES.length;
    if (next === null) return;
    e.preventDefault();
    setIdx(next);
    refs.current[next]?.focus();
  };

  return (
    <div
      role="radiogroup"
      aria-label="גודל תווים"
      dir="ltr"
      translate="no"
      onKeyDown={onKeyDown}
      className="notranslate shrink-0 flex items-stretch h-10 rounded-[10px] border overflow-hidden"
      style={{ width: 118, borderColor: "#D6DFEA", backgroundColor: "#ffffff" }}
    >
      {SCALES.map((s, i) => {
        const active = idx === i;
        return (
          <button
            key={s}
            ref={(el) => {
              refs.current[i] = el;
            }}
            type="button"
            role="radio"
            aria-checked={active}
            aria-label={LABELS[i]}
            title={LABELS[i]}
            tabIndex={active ? 0 : -1}
            onClick={() => setIdx(i)}
            className={`flex-1 min-w-0 flex items-center justify-center font-semibold transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-[#2B4C7E] ${
              active ? "text-white" : "text-[#374151] hover:bg-[#f3f4f6]"
            }`}
            style={{
              fontSize: LETTER_SIZES[i],
              borderLeft: i > 0 ? "1px solid #d4d4d4" : undefined,
              backgroundColor: active ? "#2B4C7E" : "#ffffff",
              color: active ? "#ffffff" : "#374151",
              lineHeight: 1,
            }}
          >
            A
          </button>
        );
      })}
    </div>
  );
}