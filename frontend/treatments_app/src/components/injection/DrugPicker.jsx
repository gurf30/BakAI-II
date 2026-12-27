import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Pill, Search, X } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { useLang } from "@/lib/LanguageContext";
import { AT, inDeviceLang } from "@/lib/injectionTranslations";
import TrilingualText from "@/components/injection/TrilingualText";
import { isDryOffMethod } from "@/lib/courseSpan";

// Searchable drug picker — uses a nested Dialog so typing & touch scrolling
// work reliably inside Add/Edit dialogs, and renders direct <img> thumbnails
// so box photos appear immediately alongside every drug's default preset.
export default function DrugPicker({ drugs = [], value, onSelect, rtl }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [zoom, setZoom] = useState(null);
  const inputRef = useRef(null);
  const listRef = useRef(null);

  const selected = drugs.find((d) => d.id === value);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = q
      ? drugs.filter((d) =>
          [d.name, d.noa_name, d.method, d.dose]
            .some((f) => String(f || "").toLowerCase().includes(q))
        )
      : drugs;
    return [...list].sort((a, b) => {
      const dryDiff = Number(isDryOffMethod(a.method)) - Number(isDryOffMethod(b.method));
      if (dryDiff !== 0) return dryDiff;
      const aHasDef = Boolean(String(a.method || "").trim() || String(a.dose || "").trim());
      const bHasDef = Boolean(String(b.method || "").trim() || String(b.dose || "").trim());
      if (aHasDef !== bHasDef) return Number(bHasDef) - Number(aHasDef);
      const aHasImg = Boolean(String(a.info_url || "").trim());
      const bHasImg = Boolean(String(b.info_url || "").trim());
      return Number(bHasImg) - Number(aHasImg);
    });
  }, [drugs, query]);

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
        className="w-full flex items-center gap-2 rounded-lg border px-3 min-h-11 py-1.5 text-sm font-semibold"
        style={{
          backgroundColor: "#ffffff",
          borderColor: "#cbd5e1",
          color: "#0f172a",
          fontFamily: "var(--font-body)",
        }}
      >
        {selected ? (
          <>
            <DrugThumb drug={selected} size={30} />
            <span className="truncate font-bold">{selected.name}</span>
          </>
        ) : (
          <span
            className="text-[0.6875rem] font-semibold leading-tight"
            style={{ color: "#94a3b8" }}
          >
            <TrilingualText stack t={AT.chooseDrug} />
          </span>
        )}
        <ChevronDown className="w-4 h-4 shrink-0 ms-auto" style={{ color: "#64748b" }} />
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
          className="max-w-[95vw] sm:max-w-md max-h-[85vh] p-0 gap-0 flex flex-col overflow-hidden [&>button.opacity-70]:hidden"
        >
          <div className="flex items-center justify-between px-3 py-2 border-b shrink-0" style={{ borderColor: "#e2e8f0", backgroundColor: "#EFF4FA" }}>
            <DialogTitle className="text-sm font-bold" style={{ color: "#1B365D", fontFamily: "var(--font-heading)" }}>
              <TrilingualText t={AT.chooseDrug} />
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
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={inDeviceLang(AT.searchDrug, lang)}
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

          {visible.length === 0 ? (
            <div className="py-8 text-center text-sm font-semibold" style={{ color: "#64748b" }}>
              {inDeviceLang(AT.noDrugs, lang)}
            </div>
          ) : (
            <div
              ref={listRef}
              className="flex-1 min-h-0 overflow-y-auto overscroll-contain divide-y"
              style={{ WebkitOverflowScrolling: "touch", touchAction: "pan-y", borderColor: "#f1f5f9" }}
            >
              {visible.map((d) => {
                const active = d.id === value;
                const injCount = parseInt(String(d.default_injections || ""), 10);
                const perDayCount = parseInt(String(d.per_day || "1"), 10) || 1;
                const injText = Number.isFinite(injCount) && injCount > 0 ? `${injCount}×${perDayCount}/יום` : "";
                return (
                  <div
                    key={d.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => {
                      onSelect(d.id);
                      close();
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelect(d.id);
                        close();
                      }
                    }}
                    className="w-full flex items-center gap-2.5 px-3 py-2 cursor-pointer active:bg-slate-100"
                    style={active ? { backgroundColor: "#EFF4FA" } : { backgroundColor: "#ffffff" }}
                  >
                    <DrugThumb drug={d} size={48} onZoom={setZoom} />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 min-w-0">
                        <span
                          className="truncate text-sm font-bold leading-tight"
                          style={{ color: "#0f172a" }}
                        >
                          {d.name}
                        </span>
                        {isDryOffMethod(d.method) && (
                          <span
                            className="shrink-0 rounded px-1.5 py-0.5 text-[0.625rem] font-bold whitespace-nowrap"
                            style={{ backgroundColor: "#e0e7ff", color: "#3730a3" }}
                          >
                            יבוש · מנה אחת
                          </span>
                        )}
                      </div>
                      {d.noa_name && String(d.noa_name).trim().toLowerCase() !== String(d.name || "").trim().toLowerCase() && (
                        <div className="truncate text-[0.6875rem] font-semibold" style={{ color: "#334155" }}>
                          {d.noa_name}
                        </div>
                      )}
                      {(d.dose || d.method || injText) && (
                        <div
                          className="truncate text-[0.6875rem] leading-tight mt-0.5"
                          style={{ color: "#1B365D", fontWeight: 600 }}
                        >
                          {[d.dose, injText, d.method].filter(Boolean).join(" · ")}
                        </div>
                      )}
                    </div>
                    {active && (
                      <Check className="w-5 h-5 shrink-0" style={{ color: "#2563EB" }} strokeWidth={3} />
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </DialogContent>
      </Dialog>

      {/* tap a thumbnail to look at the drug's image full size */}
      <Dialog
        open={!!zoom}
        onOpenChange={(v) => {
          if (!v) setZoom(null);
        }}
      >
        <DialogContent
          dir={rtl ? "rtl" : "ltr"}
          className="max-w-[92vw] sm:max-w-md p-3 gap-2"
        >
          <DialogTitle
            className="text-sm font-bold leading-tight pe-8"
            style={{ fontFamily: "var(--font-heading)", color: "#0f172a" }}
          >
            {zoom ? zoom.name : ""}
          </DialogTitle>
          <div
            className="flex items-center justify-center overflow-hidden rounded-lg border p-2"
            style={{ borderColor: "#e2e8f0", backgroundColor: "#ffffff" }}
          >
            {zoom && zoom.info_url && (
              <img
                src={zoom.info_url}
                alt={zoom.name || ""}
                className="w-full max-h-[60vh] object-contain"
              />
            )}
          </div>
          <button
            type="button"
            onClick={() => setZoom(null)}
            className="w-full rounded-lg font-bold text-[0.9375rem] text-white transition active:scale-[0.98]"
            style={{
              minHeight: 44,
              backgroundColor: "#2B4C7E",
              fontFamily: "var(--font-heading)",
            }}
          >
            {inDeviceLang(AT.close, lang)}
          </button>
        </DialogContent>
      </Dialog>
    </>
  );
}

// Drug image from the catalog; direct <img> loads immediately without lazy delay,
// falling back to a neutral Pill placeholder only when missing or failed.
function DrugThumb({ drug, size = 48, onZoom }) {
  const url = drug && drug.info_url;
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    setFailed(false);
  }, [url]);

  const boxStyle = {
    width: size,
    height: size,
    borderColor: "#cbd5e1",
    backgroundColor: "#ffffff",
  };

  const showImg = Boolean(url) && !failed;

  if (!showImg || !onZoom) {
    return (
      <div
        className="shrink-0 overflow-hidden rounded-md border flex items-center justify-center"
        style={boxStyle}
      >
        {showImg ? (
          <img
            src={url}
            alt={drug?.name || ""}
            loading="eager"
            onError={() => setFailed(true)}
            className="w-full h-full object-contain"
          />
        ) : (
          <Pill className="w-1/2 h-1/2" style={{ color: "#94a3b8" }} />
        )}
      </div>
    );
  }

  return (
    <button
      type="button"
      aria-label={drug?.name || ""}
      onClick={(e) => {
        e.stopPropagation();
        onZoom(drug);
      }}
      className="shrink-0 overflow-hidden rounded-md border flex items-center justify-center active:scale-95 transition"
      style={boxStyle}
    >
      <img
        src={url}
        alt={drug?.name || ""}
        loading="eager"
        onError={() => setFailed(true)}
        className="w-full h-full object-contain pointer-events-none"
      />
    </button>
  );
}
