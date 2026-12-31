import React from "react";
import moment from "moment";
import { CalendarClock } from "lucide-react";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { translateDiagnosis } from "@/lib/diagnosisTranslations";
import { useLang } from "@/lib/LanguageContext";

// The coming days' planned injections, shown when the selected day is empty.
// Picking a day jumps the injections screen to that date.
export default function UpcomingList({ tasks = [], onPick }) {
  const { lang } = useLang();
  if (tasks.length === 0) return null;

  const groups = [];
  tasks.forEach((task) => {
    const date = moment(task.injection_date).format("YYYY-MM-DD");
    const last = groups[groups.length - 1];
    if (last && last.date === date) last.items.push(task);
    else groups.push({ date, items: [task] });
  });

  return (
    <section dir={isRtlLang(lang) ? "rtl" : "ltr"}>
      <div className="flex items-center gap-1.5 px-1">
        <CalendarClock className="w-4 h-4 shrink-0" style={{ color: "#1B365D" }} />
        <h2
          className="font-bold text-sm leading-tight"
          style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}
        >
          {T.upcomingTitle[lang] || T.upcomingTitle.he}
        </h2>
      </div>

      <div className="space-y-2 mt-1">
        {groups.map((group) => (
          <div
            key={group.date}
            className="rounded-lg bg-white border overflow-hidden"
            style={{ borderColor: "#e5e7eb" }}
          >
            <button
              type="button"
              onClick={() => onPick?.(group.date)}
              className="w-full flex items-center justify-between gap-2 px-2 py-1.5 transition active:scale-[0.99]"
            >
              <span
                dir="ltr"
                className="font-bold text-[0.8125rem]"
                style={{ color: "#0f172a", fontFamily: "var(--font-heading)" }}
              >
                {moment(group.date).format("DD/MM/YYYY")}
              </span>
              <span
                className="text-[0.6875rem] font-bold px-2 py-0.5 rounded-md"
                style={{ backgroundColor: "#e2e8f0", color: "#0f172a" }}
              >
                {group.items.length}
              </span>
            </button>

            <ul className="px-2 pb-1.5 space-y-1">
              {group.items.map((task) => (
                <li key={task.id} className="flex items-center gap-2 text-[0.8125rem]">
                  <span className="font-bold shrink-0" style={{ color: "#2B4C7E" }}>
                    {task.cow_number}
                  </span>
                  <span className="truncate" style={{ color: "#334155" }}>
                    {task.drug}
                  </span>
                  {(task.reason_noa_name || task.reason) && (
                    <span
                      className="shrink-0 rounded-md border px-1.5 py-0.5 text-[0.625rem] font-bold"
                      style={{ backgroundColor: "#eef2ff", borderColor: "#c7d2fe", color: "#3730a3" }}
                    >
                      {translateDiagnosis(task.reason_noa_name || task.reason, lang)}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        ))}
      </div>
    </section>
  );
}