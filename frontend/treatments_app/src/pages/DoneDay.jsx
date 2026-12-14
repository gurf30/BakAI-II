import React, { useCallback, useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import moment from "moment";
import TaskCard from "@/components/injection/TaskCard";
import { useLang } from "@/lib/LanguageContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { farmData } from "@/lib/farmData";

// Injections of one completed day — opened from the "בוצעו" date list.
export default function DoneDay() {
  const { date } = useParams();
  const { lang } = useLang();
  const [tasks, setTasks] = useState([]);
  const [loading, setLoading] = useState(true);

  const load = useCallback(async () => {
    try {
      const items = await farmData.filter(
        "InjectionTask",
        { done: true, injection_date: date },
        undefined,
        200
      );
      setTasks(items);
    } catch (e) {
      console.error("Failed to load completed day", e);
    } finally {
      setLoading(false);
    }
  }, [date]);

  useEffect(() => {
    load();
  }, [load]);

  return (
    <div dir={isRtlLang(lang) ? "rtl" : "ltr"} className="p-2 space-y-2">
      <h2
        className="font-bold text-sm px-1"
        style={{ color: "#064e3b", fontFamily: "var(--font-heading)" }}
      >
        {moment(date).format("DD/MM/YYYY")}
      </h2>

      {loading ? (
        <div className="flex justify-center py-8">
          <div className="w-8 h-8 border-4 border-slate-200 border-t-emerald-600 rounded-full animate-spin" />
        </div>
      ) : tasks.length === 0 ? (
        <div className="text-center py-10 text-sm font-medium" style={{ color: "#475569" }}>
          {T.emptyDate[lang] || T.emptyDate.he}
        </div>
      ) : (
        <div className="space-y-1">
          {tasks.map((t) => (
            <TaskCard key={t.id} task={t} hideToggle onDeleted={load} />
          ))}
        </div>
      )}
    </div>
  );
}