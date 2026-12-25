import React from "react";
import { GT } from "@/lib/ganttTranslations";
import MilkPourGlyph from "@/components/injection/MilkPourGlyph";

const Swatch = ({ style, children }) => (
  <span
    className="inline-flex items-center justify-center rounded-sm"
    style={{ width: 20, height: 11, ...style }}
  >
    {children}
  </span>
);

// Legend is always shown in the three field languages: Hebrew, English, Thai.
const trilingual = (entry) => `${entry.he} · ${entry.en} · ${entry.th}`;

export default function GanttLegend({ variant = "treatment" }) {
  const milkStyle = {
    backgroundImage: "repeating-linear-gradient(45deg, #f59e0b 0 2px, #fde68a 2px 4px)",
  };
  const items =
    variant === "sync"
      ? [
          { key: "legendPG", style: { backgroundColor: "#db2777" } },
          { key: "legendGB", style: { backgroundColor: "#0e7490" } },
          { key: "legendInsemination", diamond: true },
        ]
      : [
          { key: "legendTreatment", style: { backgroundColor: "#0284c7" } },
          { key: "legendMilk", style: milkStyle, glyph: true },
          { key: "legendDryOff", style: { backgroundColor: "#4338ca" } },
          { key: "legendDone", dot: true },
        ];

  return (
    <div
      className="flex flex-wrap items-center gap-x-3 gap-y-1 px-2 py-1.5"
      style={{ borderTop: "1px solid #e2e8f0", backgroundColor: "#f8fafc" }}
    >
      <span className="text-[0.8125rem] font-bold" style={{ color: "#475569" }}>
        {trilingual(GT.legendTitle)}:
      </span>
      {items.map((item) => (
        <span key={item.key} className="flex items-center gap-1">
          {item.dot ? (
            <span
              className="inline-block rounded"
              style={{ width: 20, height: 11, backgroundColor: "#0284c7" }}
            >
              <span
                className="block rounded-full bg-white"
                style={{ width: 5, height: 5, marginInline: "auto", marginTop: 3 }}
              />
            </span>
          ) : item.diamond ? (
            <span
              className="inline-block"
              style={{
                width: 9,
                height: 9,
                marginInline: 6,
                transform: "rotate(45deg)",
                backgroundColor: "#a21caf",
                borderRadius: 2,
              }}
            />
          ) : (
            <Swatch style={item.style}>
              {item.glyph && <MilkPourGlyph color="#7c2d12" size={9} />}
            </Swatch>
          )}
          <span className="text-[0.8125rem] font-bold" style={{ color: "#334155" }}>
            {trilingual(GT[item.key])}
          </span>
        </span>
      ))}
    </div>
  );
}