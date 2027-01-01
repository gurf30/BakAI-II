import React, { useState, useEffect, useCallback, useMemo, useRef } from "react";
import moment from "moment";
import { dedupeTasks } from "@/lib/taskDedupe";
import SectionHeader from "@/components/injection/SectionHeader";
import TaskCard from "@/components/injection/TaskCard";
import MilkDiscardCard from "@/components/injection/MilkDiscardCard";
import UpcomingList from "@/components/injection/UpcomingList";
import { buildDiscardRows } from "@/lib/discardRows";
import { expandDay, isDryOffDrug, buildDrugCourseMap } from "@/lib/courseSpan";
import DateStrip from "@/components/injection/DateStrip";
import TrilingualText from "@/components/injection/TrilingualText";
import LastSyncedCaption from "@/components/injection/LastSyncedCaption";
import PregnantBanner from "@/components/injection/PregnantBanner";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import { useSelectedDate } from "@/lib/SelectedDateContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { fetchStateVersion, farmData, fetchHomeBootstrap, readBootCache, writeBootCache } from "@/lib/farmData";
import { getFarmId } from "@/lib/farm";
import { milkingState } from "@/lib/milking";
import { useToast } from "@/components/ui/use-toast";
import useDaySwipe from "@/hooks/useDaySwipe";

// the day strip covers 15 days back and forward — swiping stays inside it
const STRIP_DAYS = 15;
const pendingStoreKey = (farmId) => `bakai_treat_pending_updates_v1_${farmId}`;

function readPendingMap(farmId) {
  try {
    const raw = localStorage.getItem(pendingStoreKey(farmId));
    const parsed = raw ? JSON.parse(raw) : {};
    if (!parsed || typeof parsed !== "object") return {};
    const cutoff = Date.now() - 24 * 3600 * 1000;
    const clean = {};
    for (const [k, v] of Object.entries(parsed)) {
      if (v && v.id && Number(v.ts || 0) > cutoff) clean[k] = v;
    }
    return clean;
  } catch {
    return {};
  }
}

function writePendingMap(farmId, mapObj) {
  try {
    const keys = Object.keys(mapObj || {});
    if (!keys.length) localStorage.removeItem(pendingStoreKey(farmId));
    else localStorage.setItem(pendingStoreKey(farmId), JSON.stringify(mapObj));
  } catch {}
}

export default function Home() {
  const { lang } = useLang();
  const { userLabel, canEdit } = useAccessGate();
  const { toast } = useToast();
  const { selectedDate, setSelectedDate } = useSelectedDate();
  const lastVerRef = useRef(null);
  const fetchSeqRef = useRef(0);
  const bootDateLoadedRef = useRef("");
  const mutSeqRef = useRef(0);
  const lastTapTsRef = useRef({});
  const flushingRef = useRef(false);
  const pendingUpdatesRef = useRef(readPendingMap(getFarmId()));
  const [pendingCount, setPendingCount] = useState(() => Object.keys(pendingUpdatesRef.current).length);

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

  const syncPendingState = useCallback(() => {
    const farmId = getFarmId();
    writePendingMap(farmId, pendingUpdatesRef.current);
    setPendingCount(Object.keys(pendingUpdatesRef.current).length);
  }, []);

  const overlayPending = useCallback((rows) => {
    const pmap = pendingUpdatesRef.current || {};
    if (!Object.keys(pmap).length) return rows;
    return (rows || []).map((t) => {
      const p = pmap[t.id];
      if (!p) return t;
      return {
        ...t,
        done: p.done,
        done_at: p.done_at,
        done_by: p.done_by,
        _pendingSync: true,
      };
    });
  }, []);

  const patchBootCacheTask = useCallback((farmId, targetDate, taskId, patch) => {
    try {
      const cached = readBootCache(farmId, targetDate);
      if (!cached || !Array.isArray(cached.raw)) return;
      let changed = false;
      const nextRaw = cached.raw.map((r) => {
        if (r.id !== taskId) return r;
        changed = true;
        return { ...r, ...patch };
      });
      if (changed) writeBootCache(farmId, targetDate, { ...cached, raw: nextRaw });
    } catch {}
  }, []);

  const applyBootstrapPayload = useCallback((boot, targetDate) => {
    if (!boot) return;
    if (typeof boot.version === "number") lastVerRef.current = boot.version;
    const catalog = buildDrugCourseMap(boot.drug_catalog || []);
    const { list } = dedupeTasks(boot.raw || []);
    setMilking(boot.milking_map || {});
    setDiscardSource((boot.discard_source || []).filter((t) => !isDryOffDrug(t.drug, catalog)));
    setTasks(overlayPending(expandDay(list, targetDate, catalog)));
    setUpcoming((boot.upcoming || []).filter((t) => !isDryOffDrug(t.drug, catalog)));
    setWarnTasks(overlayPending((boot.warn_tasks || []).filter((t) => t.pregnant_warning === true)));
    setLoading(false);
  }, [overlayPending]);

  const loadWarn = useCallback(async () => {}, []);

  const loadTasks = useCallback(async () => {
    const farmId = getFarmId();
    const mySeq = ++fetchSeqRef.current;
    // Only paint cached bootstrap on initial load of this date — never overwrite live optimistic UI during background polls
    if (bootDateLoadedRef.current !== selectedDate) {
      bootDateLoadedRef.current = selectedDate;
      pendingUpdatesRef.current = readPendingMap(farmId);
      setPendingCount(Object.keys(pendingUpdatesRef.current).length);
      const cached = readBootCache(farmId, selectedDate);
      if (cached) {
        applyBootstrapPayload(cached, selectedDate);
      }
    }
    try {
      const boot = await fetchHomeBootstrap(selectedDate);
      if (mySeq !== fetchSeqRef.current) return;
      applyBootstrapPayload(boot, selectedDate);
    } catch (e) {
      console.error("Failed to load tasks", e);
    } finally {
      if (mySeq === fetchSeqRef.current) setLoading(false);
    }
  }, [selectedDate, applyBootstrapPayload]);

  const flushPendingUpdates = useCallback(async () => {
    if (flushingRef.current) return;
    const entries = Object.values(pendingUpdatesRef.current || {}).filter((p) => !p.inFlight);
    if (!entries.length) return;
    flushingRef.current = true;
    const farmId = getFarmId();
    let anySucceeded = false;
    try {
      for (const item of entries) {
        const curEntry = pendingUpdatesRef.current[item.id];
        if (!curEntry || curEntry.seq !== item.seq || curEntry.inFlight) continue;
        curEntry.inFlight = true;
        try {
          const updated = await farmData.update("InjectionTask", item.id, {
            done: item.done,
            done_at: item.done_at,
          });
          if (updated && typeof updated.state_version === "number") {
            lastVerRef.current = Math.max(lastVerRef.current || 0, updated.state_version);
          }
          if (pendingUpdatesRef.current[item.id]?.seq === item.seq) {
            delete pendingUpdatesRef.current[item.id];
            syncPendingState();
            anySucceeded = true;
            if (updated && updated.id) {
              setTasks((prev) => prev.map((t) => (t.id === updated.id ? { ...t, ...updated, _pendingSync: false } : t)));
              patchBootCacheTask(farmId, selectedDate, updated.id, updated);
            }
          }
        } catch (err) {
          if (pendingUpdatesRef.current[item.id]?.seq === item.seq) {
            pendingUpdatesRef.current[item.id].inFlight = false;
            if (err?.permanent) {
              delete pendingUpdatesRef.current[item.id];
              syncPendingState();
              setTasks((prev) => prev.map((t) => (t.id === item.id ? { ...t, _pendingSync: false } : t)));
              loadTasks();
              toast({
                variant: "destructive",
                title: "הסימון לא נשמר",
                description: err?.message || "שגיאה בעדכון הטיפול",
              });
            }
          }
        }
      }
    } finally {
      flushingRef.current = false;
    }
    if (anySucceeded && Object.keys(pendingUpdatesRef.current).length === 0) {
      toast({ title: "כל ההזרקות שחיכו סונכרנו בהצלחה ✓" });
    }
  }, [loadTasks, patchBootCacheTask, selectedDate, syncPendingState, toast]);

  useEffect(() => {
    loadTasks();
    loadWarn();
    flushPendingUpdates();
    // Smart 2.5s state-version polling + automatic retry flush for any offline/stalled toggles
    const interval = setInterval(async () => {
      if (Object.keys(pendingUpdatesRef.current).length > 0) {
        flushPendingUpdates();
      }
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
    const onOnline = () => flushPendingUpdates();
    const onVis = () => {
      if (document.visibilityState === "visible") flushPendingUpdates();
    };
    window.addEventListener("online", onOnline);
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(interval);
      window.removeEventListener("online", onOnline);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [loadTasks, loadWarn, flushPendingUpdates]);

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
    const nowMs = Date.now();
    const prevTap = lastTapTsRef.current[task.id] || 0;
    if (nowMs - prevTap < 380) return;
    lastTapTsRef.current[task.id] = nowMs;

    const farmId = getFarmId();
    const newDone = !task.done;
    const newDoneAt = newDone ? new Date().toISOString() : null;
    const newDoneBy = newDone ? (userLabel || "") : null;
    const seq = ++mutSeqRef.current;

    pendingUpdatesRef.current[task.id] = {
      id: task.id,
      cow_number: task.cow_number,
      done: newDone,
      done_at: newDoneAt,
      done_by: newDoneBy,
      seq,
      ts: nowMs,
      inFlight: true,
    };
    syncPendingState();

    // optimistic update
    setTasks((prev) =>
      prev.map((t) =>
        t.id === task.id
          ? { ...t, done: newDone, done_at: newDoneAt, done_by: newDoneBy, _pendingSync: false }
          : t
      )
    );
    try {
      const updated = await farmData.update("InjectionTask", task.id, {
        done: newDone,
        done_at: newDoneAt,
      });
      if (updated && typeof updated.state_version === "number") {
        lastVerRef.current = Math.max(lastVerRef.current || 0, updated.state_version);
      }
      if (pendingUpdatesRef.current[task.id]?.seq !== seq) {
        // Newer tap happened while this request was in flight; let newer state win
        return;
      }
      delete pendingUpdatesRef.current[task.id];
      syncPendingState();
      if (updated && updated.id) {
        setTasks((prev) => prev.map((t) => (t.id === updated.id ? { ...t, ...updated, _pendingSync: false } : t)));
        patchBootCacheTask(farmId, selectedDate, updated.id, updated);
      }
    } catch (e) {
      if (pendingUpdatesRef.current[task.id]?.seq !== seq) return;
      if (e?.permanent) {
        delete pendingUpdatesRef.current[task.id];
        syncPendingState();
        setTasks((prev) =>
          prev.map((t) =>
            t.id === task.id
              ? { ...t, done: task.done, done_at: task.done_at, done_by: task.done_by, _pendingSync: false }
              : t
          )
        );
        toast({
          variant: "destructive",
          title: "הסימון לא נשמר",
          description: e?.message || "שגיאה בשמירת ההזרקה",
        });
      } else {
        // Keep user's checkmark & queue automatic background retry instead of silently unchecking
        pendingUpdatesRef.current[task.id].inFlight = false;
        syncPendingState();
        setTasks((prev) =>
          prev.map((t) => (t.id === task.id ? { ...t, _pendingSync: true } : t))
        );
        toast({
          title: "בעיית קליטה — נשמר לשליחה אוטומטית",
          description: `פרה ${task.cow_number}: תיסונכרן מיד כשהרשת תחזור`,
        });
      }
      console.error("Failed to update task", e);
    }
  }, [canEdit, patchBootCacheTask, selectedDate, syncPendingState, toast, userLabel]);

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
        {pendingCount > 0 && (
          <div
            className="flex items-center justify-between gap-2 rounded-lg border px-3 py-1.5 text-xs font-bold"
            style={{ backgroundColor: "#fffbeb", borderColor: "#f59e0b", color: "#92400e" }}
          >
            <span>⏳ ממתין לסנכרון ברשת ({pendingCount}) — נשלח אוטומטית</span>
            <button
              type="button"
              onClick={flushPendingUpdates}
              className="rounded border px-2 py-0.5 text-[11px] font-extrabold bg-white"
              style={{ borderColor: "#f59e0b", color: "#92400e" }}
            >
              נסה עכשיו
            </button>
          </div>
        )}

        {loading ? (
          <div className="flex justify-center py-8">
            <div className="w-8 h-8 border-4 border-slate-200 border-t-[#2563EB] rounded-full animate-spin" />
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
                      <MilkDiscardCard key={t.id} task={t} onDeleted={loadTasks} />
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