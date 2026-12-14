import React, { useState, useEffect } from "react";
import { base44 } from "@/api/base44Client";
import TrilingualText from "./TrilingualText";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

export default function LastSyncedCaption() {
  const { lang } = useLang();
  const [syncedAt, setSyncedAt] = useState(null);

  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const records = await base44.entities.SyncMeta.list();
        const first = Array.isArray(records) ? records[0] : null;
        if (alive) setSyncedAt(first && first.synced_at ? first.synced_at : null);
      } catch {
        if (alive) setSyncedAt(null);
      }
    };
    load();
    const interval = setInterval(load, 60000);
    return () => {
      alive = false;
      clearInterval(interval);
    };
  }, []);

  if (!syncedAt) return null;

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="text-center text-[0.6875rem] py-0.5 shrink-0"
      style={{ color: "#64748b" }}
    >
      <TrilingualText t={T.lastSynced} /> {syncedAt}
    </div>
  );
}