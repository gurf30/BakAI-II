import React, { useCallback, useEffect, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { CalendarRange, CheckCircle2, SlidersHorizontal, Syringe } from "lucide-react";
import { GT } from "@/lib/ganttTranslations";
import { dedupeTasks } from "@/lib/taskDedupe";
import { useLang } from "@/lib/LanguageContext";
import { useSelectedDate } from "@/lib/SelectedDateContext";
import { farmData } from "@/lib/farmData";
import { T, isRtlLang } from "@/lib/injectionTranslations";

const TABS = [
  { path: "/", icon: Syringe, label: T.tabInjections },
  { path: "/done", icon: CheckCircle2, label: T.tabDone },
  { path: "/gantt", icon: CalendarRange, label: GT.navLabel },
  { path: "/rules", icon: SlidersHorizontal, label: T.rulesTitle },
];

// G-Standard navigation — a single top tab row under the header.
export default function NavTabs() {
  const { lang } = useLang();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  // the selected day's execution statistics, shown inside the "done" tab
  const { selectedDate } = useSelectedDate();
  const [stats, setStats] = useState(null);

  const loadStats = useCallback(async () => {
    try {
      const raw = await farmData.filter(
        "InjectionTask",
        { injection_date: selectedDate },
        undefined,
        500
      );
      const { list } = dedupeTasks(raw);
      setStats({
        done: list.filter((t) => t.done).length,
        total: list.length,
      });
    } catch (e) {
      console.error("Failed to load the day's statistics", e);
    }
  }, [selectedDate]);

  useEffect(() => {
    loadStats();
    const interval = setInterval(loadStats, 60000);
    const handler = () => loadStats();
    window.addEventListener("injection-tasks-changed", handler);
    return () => {
      clearInterval(interval);
      window.removeEventListener("injection-tasks-changed", handler);
    };
  }, [loadStats]);

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="no-print shrink-0 flex items-center gap-1.5 px-2 py-1.5 overflow-x-auto no-scrollbar"
      style={{ backgroundColor: "#F7F5EF", borderBottom: "1px solid #D6DFEA" }}
    >
      {TABS.map((tab) => {
        const active = tab.path === "/" ? pathname === "/" : pathname.startsWith(tab.path);
        const Icon = tab.icon;
        return (
          <button
            key={tab.path}
            type="button"
            onClick={() => navigate(tab.path)}
            className="shrink-0 flex items-center gap-1.5 rounded-lg px-3 text-[0.8125rem] font-bold transition active:scale-95"
            style={{
              height: 44,
              backgroundColor: active ? "#1B365D" : "#E7EEF6",
              color: active ? "#ffffff" : "#1B365D",
              border: active ? "1px solid #1B365D" : "1px solid #D6DFEA",
            }}
          >
            <Icon className="w-4 h-4 shrink-0" />
            <span>{tab.label[lang] || tab.label.he}</span>
            {tab.path === "/done" && stats && stats.total > 0 && (
              <span
                dir="ltr"
                className="rounded-md px-1.5 py-0.5 text-[0.6875rem] font-bold leading-none"
                style={{
                  backgroundColor: active ? "rgba(255,255,255,0.24)" : "#ffffff",
                  color: active ? "#ffffff" : "#1B365D",
                }}
              >
                {stats.done}/{stats.total}
              </span>
            )}
          </button>
        );
      })}
    </div>
  );
}