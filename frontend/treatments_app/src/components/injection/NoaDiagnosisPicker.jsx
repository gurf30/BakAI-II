import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Search, X } from "lucide-react";
import { useLang } from "@/lib/LanguageContext";
import { diagnosisSearchTerms, translateDiagnosis, translateTopic } from "@/lib/diagnosisTranslations";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";

// Picks a real diagnosis out of Noa's catalog (NoaDiagnosis, in_use=true).
// Uses a nested Dialog for reliable mobile focus & touch scroll.
export default function NoaDiagnosisPicker({
  diagnoses,
  value,
  onSelect,
  rtl,
  placeholder,
  searchPlaceholder,
  emptyText,
}) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const inputRef = useRef(null);

  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    const filtered = (diagnoses || []).filter(
      (d) =>
        !q ||
        String(d.search_key || "").toLowerCase().includes(q) ||
        diagnosisSearchTerms(d.name, d.topic).toLowerCase().includes(q) ||
        String(d.code || "").includes(q) ||
        String(d.name || "").toLowerCase().includes(q) ||
        String(d.topic || "").toLowerCase().includes(q)
    );
    const map = new Map();
    filtered.forEach((d) => {
      const topic = d.topic || "—";
      if (!map.has(topic)) map.set(topic, []);
      map.get(topic).push(d);
    });
    return Array.from(map.entries())
      .sort((a, b) => translateTopic(a[0], lang).localeCompare(translateTopic(b[0], lang), lang === "he" ? "he" : "en"))
      .map(([topic, list]) => ({
        topic: translateTopic(topic, lang),
        list: [...list].sort((a, b) => (a.code || 0) - (b.code || 0)),
      }));
  }, [diagnoses, query, lang]);

  useEffect(() => {
    if (!open) return;
    const id = setTimeout(() => inputRef.current?.focus(), 40);
    return () => clearTimeout(id);
  }, [open]);

  const close = () => {
    setQuery("");
    setOpen(false);
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="w-full flex items-center justify-between gap-2 rounded-lg border px-3 min-h-11 py-1.5 text-sm font-semibold"
        style={{
          backgroundColor: "#ffffff",
          borderColor: "#cbd5e1",
          color: value ? "#0f172a" : "#94a3b8",
          fontFamily: "var(--font-body)",
        }}
      >
        <span className="min-w-0 truncate">
          {value ? `${translateDiagnosis(value.name, lang)} · ${value.code}` : placeholder}
        </span>
        <ChevronDown className="w-4 h-4 shrink-0" style={{ color: "#64748b" }} />
      </button>

      <Dialog open={open} onOpenChange={(o) => (o ? setOpen(true) : close())}>
        <DialogContent
          dir={rtl ? "rtl" : "ltr"}
          className="max-w-[95vw] sm:max-w-md max-h-[84vh] p-0 gap-0 flex flex-col overflow-hidden [&>button.opacity-70]:hidden"
        >
          <div className="flex items-center justify-between px-3 py-2 border-b shrink-0" style={{ borderColor: "#e2e8f0", backgroundColor: "#EFF4FA" }}>
            <DialogTitle className="text-sm font-bold" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
              {placeholder}
            </DialogTitle>
            <button
              type="button"
              onClick={close}
              aria-label="סגור"
              className="w-8 h-8 rounded-full border flex items-center justify-center bg-white"
              style={{ borderColor: "#cbd5e1", color: "#334155" }}
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          <div className="flex items-center gap-2 border-b px-3 shrink-0 bg-white" style={{ borderColor: "#e2e8f0" }}>
            <Search className="w-4 h-4 shrink-0" style={{ color: "#64748b" }} />
            <input
              ref={inputRef}
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={searchPlaceholder}
              className="flex-1 h-11 bg-transparent text-sm font-semibold outline-none"
              style={{ color: "#0f172a", fontFamily: "var(--font-body)" }}
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery("")}
                className="p-1 rounded-full"
                style={{ color: "#64748b" }}
                aria-label="נקה"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>

          <div
            className="flex-1 min-h-0 overflow-y-auto overscroll-contain"
            style={{ WebkitOverflowScrolling: "touch", touchAction: "pan-y" }}
          >
            {groups.length === 0 ? (
              <div className="py-8 text-center text-sm" style={{ color: "#94a3b8" }}>
                {emptyText}
              </div>
            ) : (
              groups.map((g) => (
                <div key={g.topic} className="py-1">
                  <div
                    className="px-3 py-1 text-[0.6875rem] font-bold sticky top-0"
                    style={{ color: "#1B365D", backgroundColor: "#EFF4FA" }}
                  >
                    {g.topic}
                  </div>
                  {g.list.map((d) => {
                    const selected = value && value.code === d.code;
                    return (
                      <button
                        key={`${d.code}-${d.name}`}
                        type="button"
                        onClick={() => {
                          onSelect(d);
                          close();
                        }}
                        className="w-full flex items-center justify-between gap-2 px-3 py-2 text-sm font-semibold text-start active:bg-slate-100"
                        style={selected ? { backgroundColor: "#EFF4FA", color: "#2B4C7E" } : { backgroundColor: "#ffffff", color: "#0f172a" }}
                      >
                        <span className="flex-1 min-w-0 truncate">{translateDiagnosis(d.name, lang)}</span>
                        <span className="shrink-0 flex items-center gap-1 text-[0.6875rem] font-bold" style={{ color: "#64748b" }}>
                          {d.code}
                          {selected && <Check className="w-4 h-4" style={{ color: "#2563EB" }} strokeWidth={3} />}
                        </span>
                      </button>
                    );
                  })}
                </div>
              ))
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
