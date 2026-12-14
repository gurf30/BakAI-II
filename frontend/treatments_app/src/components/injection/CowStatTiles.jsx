import React from "react";
import { CS } from "@/lib/cowSummaryTranslations";
import { fmtDate } from "@/lib/cowTreatments";
import { useLang } from "@/lib/LanguageContext";

const show = (v) => (v === null || v === undefined || v === "" ? "—" : String(v));

// Latest production / health figures from the vet app.
export default function CowStatTiles({ stats }) {
  const { lang } = useLang();
  if (!stats) return null;

  const tiles = [
    { label: CS.milk, value: stats.milk },
    { label: CS.rumination, value: stats.rumination },
    { label: CS.eating, value: stats.eating },
    { label: CS.bcs, value: stats.bcs },
  ];

  return (
    <div>
      <div className="grid grid-cols-4 gap-1.5">
        {tiles.map((t) => (
          <div
            key={t.label.en}
            className="rounded-lg border px-1 py-1.5 text-center"
            style={{ borderColor: "#e2e8f0", backgroundColor: "#f8fafc" }}
          >
            <div className="text-[1rem] font-bold leading-none" style={{ color: "#004d40", fontFamily: "var(--font-heading)" }}>
              {show(t.value)}
            </div>
            <div className="text-[0.5625rem] font-semibold leading-tight mt-1" style={{ color: "#475569" }}>
              {t.label[lang] || t.label.he}
            </div>
          </div>
        ))}
      </div>
      <p className="text-[0.625rem] mt-1" style={{ color: "#64748b" }}>
        {CS.dataFrom[lang] || CS.dataFrom.he} <span dir="ltr">{fmtDate(stats.date)}</span>
      </p>
    </div>
  );
}