import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import moment from "moment";
import { dedupeTasks } from "@/lib/taskDedupe";
import SectionHeader from "@/components/injection/SectionHeader";
import TaskCard from "@/components/injection/TaskCard";
import MilkDiscardCard from "@/components/injection/MilkDiscardCard";
import UpcomingList from "@/components/injection/UpcomingList";
import { buildDiscardRows } from "@/lib/discardRows";
import { expandDay, isDryOffDrug, loadDrugCourseInfo } from "@/lib/courseSpan";
import DateStrip from "@/components/injection/DateStrip";
import TrilingualText from "@/components/injection/TrilingualText";
import LastSyncedCaption from "@/components/injection/LastSyncedCaption";
import PregnantBanner from "@/components/injection/PregnantBanner";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import { useSelectedDate } from "@/lib/SelectedDateContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { fetchStateVersion, farmData } from "@/lib/farmData";
import { loadMilkingMap, milkingState } from "@/lib/milking";
import useDaySwipe from "@/hooks/useDaySwipe";

// the day strip covers 15 days back and forward — swiping stays inside it
const STRIP_DAYS = 15;

export default function Home() {
  const { lang } = useLang();
  const { userLabel, canEdit } = useAccessGate();
  const { selectedDate, setSelectedDate } = useSelectedDate();
  const lastVerRef = useRef(null);

  // swiping the list left/right moves one day forward/back
  const shiftDay = useCallback(
    (delta) => {
      const next = moment(selectedDate, "YYYY-MM-DD").add(delta, "days");
      const distance = Math.abs(next.diff(moment(), "days"));
      if (distance > STRIP_DAYS) return;
      setSelectedDate(next.format("YYYY-MM-DD"));
    },
    [selectedDate, setSelectedDate]
  );
  const { offset: swipeOffset, handlers: swipeHandlers } = useDaySwipe({
    onNext: () => shiftDay(1),
    onPrev: () => shiftDay(-1),
  });
  const [tasks, setTasks] = useState([]);
  // cow number → is_milking, loaded once for the whole screen
  const [milking, setMilking] = useState({});
  // treatment rows whose milk-discard period still covers the selected day
  const [discardSource, setDiscardSource] = useState([]);
  const [loading, setLoading] = useState(true);
  // planned injections of the coming week — shown when the selected day is empty
  const [upcoming, setUpcoming] = useState([]);

  // today & tomorrow — for the permanent forbidden-injection banner
  const todayStr = moment().format("YYYY-MM-DD");
  const tomorrowStr = moment().add(1, "day").format("YYYY-MM-DD");
  const [warnTasks, setWarnTasks] = useState([]);
  const loadWarn = useCallback(async () => {
    try {
      const data = await farmData.filter("InjectionTask", {
        pregnant_warning: true,
        injection_date: { $in: [todayStr, tomorrowStr] },
      });
      setWarnTasks(data.filter((t) => t.pregnant_warning === true));
    } catch (e) {
      console.error("Failed to load pregnancy warnings", e);
    }
  }, [todayStr, tomorrowStr]);

  const loadTasks = useCallback(async () => {
    try {
      const [raw, discardData] = await Promise.all([
        // the selected day plus every course that can still be running on it
        farmData.filter(
          "InjectionTask",
          {
            injection_date: {
              $gte: moment(selectedDate).subtract(30, "days").format("YYYY-MM-DD"),
              $lte: selectedDate,
            },
          },
          "-injection_date",
          500
        ),
        // recent treatment rows that require a discard — the row's own dates
        // decide whether the selected day is still inside the discard period
        farmData.filter("InjectionTask", {
          section: "treatment",
          milk_discard_required: true,
          // the whole course, including its later rows — they carry the end
          // of the discard period
          injection_date: {
            $gte: moment(selectedDate).subtract(45, "days").format("YYYY-MM-DD"),
          },
        }),
      ]);
      // an identical treatment that arrived from the excel overrides a
      // manually-added one — it is hidden on screen only, never deleted
      const { list } = dedupeTasks(raw);
      // one row is one day of a course — show it on every day of its course
      const catalog = await loadDrugCourseInfo();
      const milkMap = await loadMilkingMap();
      setMilking(milkMap);
      // dry-off (יבוש) rows are stored but never shown on a day
      setDiscardSource(discardData.filter((t) => !isDryOffDrug(t.drug, catalog)));
      setTasks(expandDay(list, selectedDate, catalog));

      // the coming week's planned injections — read only, never a delete
      try {
        const next = await farmData.filter(
          "InjectionTask",
          {
            section: { $in: ["treatment", "sync"] },
            injection_date: {
              $gt: selectedDate,
              $lte: moment(selectedDate).add(7, "days").format("YYYY-MM-DD"),
            },
          },
          "injection_date",
          40
        );
        setUpcoming(next.filter((t) => !isDryOffDrug(t.drug, catalog)));
      } catch (e) {
        setUpcoming([]);
      }
    } catch (e) {
      console.error("Failed to load tasks", e);
    } finally {
      setLoading(false);
    }
  }, [selectedDate]);

  useEffect(() => {
    loadTasks();
    loadWarn();
    // Smart 2.5s state-version polling: checks monotonic Neon counter and refreshes across phones immediately
    const interval = setInterval(async () => {
      try {
        const st = await fetchStateVersion();
        if (lastVerRef.current !== null && st.version !== lastVerRef.current) {
          lastVerRef.current = st.version;
          loadTasks();
          loadWarn();
          window.dispatchEvent(new Event("injection-tasks-changed"));
        } else if (lastVerRef.current === null) {
          lastVerRef.current = st.version;
        }
      } catch {
        /* ignore transient network hiccups */
      }
    }, 2500);
    return () => {
      clearInterval(interval);
    };
  }, [loadTasks, loadWarn]);

  // a treatment added from the floating "+" (rendered by the shell) refreshes the list
  useEffect(() => {
    const handler = () => {
      loadTasks();
      loadWarn();
    };
    window.addEventListener("injection-tasks-changed", handler);
    return () => window.removeEventListener("injection-tasks-changed", handler);
  }, [loadTasks, loadWarn]);

  const toggle = useCallback(async (task) => {
    if (!canEdit) return;
    const newDone = !task.done;
    const newDoneAt = newDone ? new Date().toISOString() : null;
    const newDoneBy = newDone ? (userLabel || "") : null;
    // optimistic update
    setTasks((prev) =>
      prev.map((t) =>
        t.id === task.id ? { ...t, done: newDone, done_at: newDoneAt, done_by: newDoneBy } : t
      )
    );
    try {
      const updated = await farmData.update("InjectionTask", task.id, {
        done: newDone,
        done_at: newDoneAt,
      });
      if (updated && updated.id) {
        setTasks((prev) => prev.map((t) => (t.id === updated.id ? { ...t, ...updated } : t)));
      }
      window.dispatchEvent(new Event("injection-tasks-changed"));
    } catch (e) {
      // revert on failure
      setTasks((prev) =>
        prev.map((t) =>
          t.id === task.id ? { ...t, done: task.done, done_at: task.done_at, done_by: task.done_by } : t
        )
      );
      console.error("Failed to update task", e);
    }
  }, [canEdit, userLabel]);

  const todayTasks = useMemo(
    () =>
      tasks.filter((t) => {
        if (!t.injection_date) return false;
        return moment(t.injection_date).format("YYYY-MM-DD") === selectedDate;
      }),
    [tasks, selectedDate]
  );

  // a cow with several active treatments shows them together, consecutive
  const byCow = (a, b) => {
    const na = parseInt(a.cow_number, 10);
    const nb = parseInt(b.cow_number, 10);
    if (!isNaN(na) && !isNaN(nb)) return na - nb;
    return String(a.cow_number).localeCompare(String(b.cow_number));
  };
  // a forbidden injection for a pregnant cow always sorts to the top
  const sortTasks = (a, b) => {
    const pa = a.pregnant_warning === true ? 0 : 1;
    const pb = b.pregnant_warning === true ? 0 : 1;
    if (pa !== pb) return pa - pb;
    return byCow(a, b);
  };
  // a dry / young / fattening cow has no milk to throw away
  const noMilk = (cow) => milkingState(milking, cow) === false;
  const treatmentTasks = todayTasks.filter((t) => t.section === "treatment").sort(sortTasks);
  const syncTasks = todayTasks.filter((t) => t.section === "sync").sort(sortTasks);
  const discardTasks = todayTasks
    .filter((t) => t.section === "discard" && !noMilk(t.cow_number))
    .sort(sortTasks);
  // milk discard is derived from the treatment rows; a real synced 'discard'
  // row for the same cow wins, so no duplicate is shown
  const derivedDiscard = buildDiscardRows(
    discardSource,
    selectedDate,
    discardTasks.map((t) => t.cow_number)
  ).filter((t) => !noMilk(t.cow_number));
  const discardList = [...discardTasks, ...derivedDiscard].sort(byCow);
  const total = todayTasks.length;

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="pb-2"
      {...swipeHandlers}
      style={{
        transform: `translateX(${swipeOffset}px)`,
        transition: swipeOffset === 0 ? "transform 150ms ease-out" : "none",
      }}
    >
      {warnTasks.length > 0 && <PregnantBanner tasks={warnTasks} />}
      <DateStrip selectedDate={selectedDate} onChange={setSelectedDate} />

      <div className="p-2 space-y-3">
        <LastSyncedCaption />

        {loading ? (
          <div className="flex justify-center py-8">
            <div className="w-8 h-8 border-4 border-slate-200 border-t-emerald-600 rounded-full animate-spin" />
          </div>
        ) : total === 0 && discardList.length === 0 ? (
          <div
            className="text-center py-6 text-sm font-bold rounded-lg bg-white border"
            style={{ color: "#334155", borderColor: "#e5e7eb" }}
          >
            <TrilingualText stack t={selectedDate === todayStr ? T.emptyToday : T.emptyDate} />
          </div>
        ) : (
          <>
            <section>
              <SectionHeader
                t={T.treatmentSection}
                count={`${treatmentTasks.filter((t) => t.done).length}/${treatmentTasks.length}`}
              />
              <div className="space-y-1 mt-1">
                {treatmentTasks.length === 0 ? (
                  <div className="text-sm text-center py-2" style={{ color: "#94a3b8" }}>
                    —
                  </div>
                ) : (
                  treatmentTasks.map((t) => (
                    <TaskCard
                      key={t.id}
                      task={t}
                      onToggle={toggle}
                      onDeleted={loadTasks}
                      isMilking={milkingState(milking, t.cow_number)}
                    />
                  ))
                )}
              </div>
            </section>

            <section>
              <SectionHeader
                t={T.syncSection}
                count={`${syncTasks.filter((t) => t.done).length}/${syncTasks.length}`}
              />
              <div className="space-y-1 mt-1">
                {syncTasks.length === 0 ? (
                  <div className="text-sm text-center py-2" style={{ color: "#94a3b8" }}>
                    —
                  </div>
                ) : (
                  syncTasks.map((t) => (
                    <TaskCard
                      key={t.id}
                      task={t}
                      onToggle={toggle}
                      onDeleted={loadTasks}
                      isMilking={milkingState(milking, t.cow_number)}
                    />
                  ))
                )}
              </div>
            </section>

            <section>
              <SectionHeader
                t={T.discardSection}
                count={String(discardList.length)}
              />
              <div className="space-y-1 mt-1">
                {discardList.length === 0 ? (
                  <div className="text-sm text-center py-2" style={{ color: "#94a3b8" }}>
                    —
                  </div>
                ) : (
                  discardList.map((t) =>
                    t.derived ? (
                      <MilkDiscardCard key={t.id} task={t} />
                    ) : (
                      <TaskCard
                        key={t.id}
                        task={t}
                        onToggle={toggle}
                        onDeleted={loadTasks}
                        isMilking={milkingState(milking, t.cow_number)}
                      />
                    )
                  )
                )}
              </div>
            </section>
          </>
        )}

        {/* the selected day only, then the coming week — nothing outside it */}
        {!loading && <UpcomingList tasks={upcoming} onPick={setSelectedDate} />}
      </div>
    </div>
  );
}