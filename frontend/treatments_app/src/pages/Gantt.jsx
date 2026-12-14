import React, { useCallback, useEffect, useMemo, useState } from "react";
import moment from "moment";
import GanttControls from "@/components/injection/GanttControls";
import GanttSheet from "@/components/injection/GanttSheet";
import { addDays, loadDrugCourseInfo } from "@/lib/courseSpan";
import { buildGantt } from "@/lib/ganttData";
import { farmData } from "@/lib/farmData";
import { loadMilkingMap } from "@/lib/milking";
import { useFarm } from "@/lib/FarmContext";
import { useLang } from "@/lib/LanguageContext";
import { isRtlLang } from "@/lib/injectionTranslations";
import { GT } from "@/lib/ganttTranslations";

// Two printable gantt sheets: continuous treatment courses, and sync injections.
export default function Gantt() {
  const { lang } = useLang();
  const { farmLabel } = useFarm();
  const rtl = isRtlLang(lang);

  // the chart opens 3 days back, so the days just before today stay visible
  const [anchor, setAnchor] = useState(() => moment().subtract(3, "days").format("YYYY-MM-DD"));
  const [days, setDays] = useState(14);
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState([]);
  const [catalog, setCatalog] = useState({});
  // cow number → is_milking: milk discard is shown for milking cows only
  const [milking, setMilking] = useState({});
  const [loading, setLoading] = useState(true);

  const from = anchor;
  const to = addDays(anchor, days - 1);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    (async () => {
      try {
        const [data, cat, milkMap] = await Promise.all([
          // courses that started earlier can still run into this range
          farmData.filter(
            "InjectionTask",
            { injection_date: { $gte: addDays(from, -90), $lte: to } },
            "-injection_date",
            1000
          ),
          loadDrugCourseInfo(),
          loadMilkingMap(),
        ]);
        if (!alive) return;
        setRows(Array.isArray(data) ? data : []);
        setCatalog(cat || {});
        setMilking(milkMap || {});
      } catch (e) {
        console.error("Failed to load the gantt data", e);
        if (alive) setRows([]);
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => {
      alive = false;
    };
  }, [from, to]);

  const dayList = useMemo(
    () => Array.from({ length: days }, (_, i) => addDays(from, i)),
    [from, days]
  );

  // the two kinds of work get their own chart
  const today = moment().format("YYYY-MM-DD");
  const nonMilking = useCallback(
    (cow) => milking[String(cow ?? "").trim()] === false,
    [milking]
  );
  const treatmentRows = useMemo(
    () => buildGantt(rows, catalog, from, to, { section: "treatment", query, today, nonMilking }),
    [rows, catalog, from, to, query, today, nonMilking]
  );
  const syncRows = useMemo(
    () => buildGantt(rows, catalog, from, to, { section: "sync", query, today, nonMilking }),
    [rows, catalog, from, to, query, today, nonMilking]
  );

  // the arrows move the chart one day at a time
  const shift = useCallback((delta) => {
    setAnchor((prev) => addDays(prev, delta));
  }, []);

  const resetToday = useCallback(
    () => setAnchor(moment().subtract(3, "days").format("YYYY-MM-DD")),
    []
  );
  const handlePrint = useCallback(() => window.print(), []);

  return (
    <div dir={rtl ? "rtl" : "ltr"} className="pb-2">
      <GanttControls
        lang={lang}
        rtl={rtl}
        days={days}
        onDays={setDays}
        onShift={shift}
        onToday={resetToday}
        query={query}
        onQuery={setQuery}
        onPrint={handlePrint}
      />

      <div className="px-2 space-y-3">
        <GanttSheet
          title={GT.treatmentTitle[lang] || GT.treatmentTitle.he}
          empty={GT.empty[lang] || GT.empty.he}
          color="#059669"
          from={from}
          to={to}
          days={dayList}
          rows={treatmentRows}
          lang={lang}
          farmLabel={farmLabel}
          loading={loading}
        />
        <GanttSheet
          title={GT.syncTitle[lang] || GT.syncTitle.he}
          empty={GT.emptySync[lang] || GT.emptySync.he}
          color="#2563eb"
          variant="sync"
          from={from}
          to={to}
          days={dayList}
          rows={syncRows}
          lang={lang}
          farmLabel={farmLabel}
          loading={loading}
        />
      </div>
    </div>
  );
}