import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Search, X } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { AT, inDeviceLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import TrilingualText from "./TrilingualText";

// Searchable cow number picker over the herd (AllowedCow).
// Uses a nested Dialog instead of a Popover inside Dialog so mobile focus,
// Hebrew/numeric keyboard typing, and touch scrolling work natively.
export default function CowPicker({ cows = [], value, onChange, rtl }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const inputRef = useRef(null);
  const listRef = useRef(null);

  const visible = useMemo(() => {
    const q = query.trim();
    const list = q ? cows.filter((c) => String(c).includes(q)) : cows;
    if (!q) return list;
    return [...list].sort((a, b) => {
      const sa = String(a);
      const sb = String(b);
      if (sa === q && sb !== q) return -1;
      if (sb === q && sa !== q) return 1;
      const pa = sa.startsWith(q);
      const pb = sb.startsWith(q);
      if (pa !== pb) return Number(pb) - Number(pa);
      return sa.localeCompare(sb, "he", { numeric: true });
    });
  }, [cows, query]);

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [query]);

  useEffect(() => {
    if (!open) return;
    const id = setTimeout(() => inputRef.current?.focus(), 40);
    return () => clearTimeout(id);
  }, [open]);

  const close = () => {
    setOpen(false);
    setQuery("");
  };

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="w-full flex items-center justify-between rounded-lg border px-3 min-h-11 py-1.5 text-sm font-semibold"
        style={{
          backgroundColor: "#ffffff",
          borderColor: "#cbd5e1",
          color: "#0f172a",
          fontFamily: "var(--font-body)",
        }}
      >
        {value ? (
          <span className="font-bold text-base" dir="ltr">{value}</span>
        ) : (
          <span
            className="text-[0.6875rem] font-semibold leading-tight"
            style={{ color: "#94a3b8" }}
          >
            <TrilingualText stack t={AT.chooseCow} />
          </span>
        )}
        <ChevronDown className="w-4 h-4 shrink-0" style={{ color: "#64748b" }} />
      </button>

      <Dialog
        open={open}
        onOpenChange={(v) => {
          if (!v) close();
          else setOpen(true);
        }}
      >
        <DialogContent
          dir={rtl ? "rtl" : "ltr"}
          className="max-w-[94vw] sm:max-w-sm max-h-[82vh] p-0 gap-0 flex flex-col overflow-hidden [&>button.opacity-70]:hidden"
        >
          <div className="flex items-center justify-between px-3 py-2 border-b shrink-0" style={{ borderColor: "#e2e8f0", backgroundColor: "#EFF4FA" }}>
            <DialogTitle className="text-sm font-bold" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
              <TrilingualText t={AT.chooseCow} />
            </DialogTitle>
            <button
              type="button"
              onClick={close}
              aria-label={inDeviceLang(AT.close, lang)}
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
              type="search"
              inputMode="numeric"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={inDeviceLang(AT.searchCow, lang)}
              className="flex-1 h-11 bg-transparent text-base font-semibold outline-none"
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

          {visible.length === 0 ? (
            <div className="py-8 px-4 text-center text-sm font-semibold" style={{ color: "#dc2626" }}>
              <TrilingualText t={AT.noCows} />
            </div>
          ) : (
            <div
              ref={listRef}
              className="flex-1 min-h-0 overflow-y-auto overscroll-contain divide-y"
              style={{ WebkitOverflowScrolling: "touch", touchAction: "pan-y", borderColor: "#f1f5f9" }}
            >
              {visible.map((c) => {
                const active = c === value;
                return (
                  <button
                    key={c}
                    type="button"
                    onClick={() => {
                      onChange(c);
                      close();
                    }}
                    className="w-full flex items-center justify-between px-4 py-3 text-base font-bold transition active:bg-slate-100"
                    style={{
                      backgroundColor: active ? "#EFF4FA" : "#ffffff",
                      color: active ? "#1B365D" : "#0f172a",
                      fontFamily: "var(--font-heading)",
                    }}
                  >
                    <span dir="ltr">{c}</span>
                    {active && <Check className="w-4 h-4 shrink-0" style={{ color: "#2563EB" }} strokeWidth={3} />}
                  </button>
                );
              })}
            </div>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}
