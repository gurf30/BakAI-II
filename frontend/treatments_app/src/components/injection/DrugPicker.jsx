import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Pill, Search } from "lucide-react";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Dialog,
  DialogContent,
  DialogTitle,
} from "@/components/ui/dialog";
import { Image } from "@/components/ui/image";
import { useLang } from "@/lib/LanguageContext";
import { AT, inDeviceLang } from "@/lib/injectionTranslations";
import TrilingualText from "@/components/injection/TrilingualText";
import { isDryOffMethod } from "@/lib/courseSpan";

// Searchable drug picker — each row carries the drug's catalog image so a
// worker can find the right box by sight instead of reading 300 names.
export default function DrugPicker({ drugs = [], value, onSelect, rtl }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [zoom, setZoom] = useState(null);
  const listRef = useRef(null);

  const selected = drugs.find((d) => d.id === value);

  // manual match across English/Hebrew names & method so searching is immediate;
  // configured drugs with defaults and photos appear before sparse entries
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

  const close = () => {
    setOpen(false);
    setQuery("");
  };

  return (
    <Popover
      open={open}
      onOpenChange={(v) => {
        // the query survives closing so an enlarged image can be dismissed
        // and the same filtered list picked up again
        setOpen(v);
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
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
              <DrugThumb drug={selected} size={28} />
              <span className="truncate">{selected.name}</span>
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
      </PopoverTrigger>

      <PopoverContent
        dir={rtl ? "rtl" : "ltr"}
        className="w-[min(92vw,24rem)] p-0 flex flex-col overflow-hidden max-h-[70vh]"
        align="start"
      >
        <div
          className="flex items-center gap-2 border-b px-3 shrink-0"
          style={{ borderColor: "#e2e8f0" }}
        >
          <Search className="w-4 h-4 shrink-0" style={{ color: "#94a3b8" }} />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={inDeviceLang(AT.searchDrug, lang)}
            className="flex-1 h-11 bg-transparent text-sm outline-none"
            style={{ color: "#0f172a", fontFamily: "var(--font-body)" }}
          />
        </div>

        {visible.length === 0 ? (
          <div className="py-6 text-center text-sm" style={{ color: "#94a3b8" }}>
            {inDeviceLang(AT.noDrugs, lang)}
          </div>
        ) : (
          <div
            ref={listRef}
            className="flex-1 min-h-0 overflow-y-auto overscroll-contain"
            style={{ WebkitOverflowScrolling: "touch", touchAction: "pan-y" }}
          >
            {visible.map((d) => {
              const active = d.id === value;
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
                  className="w-full flex items-center gap-2 px-2 py-1.5 cursor-pointer active:bg-slate-50"
                  style={active ? { backgroundColor: "#EFF4FA" } : undefined}
                >
                  <DrugThumb drug={d} size={40} onZoom={setZoom} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1 min-w-0">
                      <span
                        className="truncate text-[0.8125rem] font-bold leading-tight"
                        style={{ color: "#0f172a" }}
                      >
                        {d.name}
                      </span>
                      {isDryOffMethod(d.method) && (
                        <span
                          className="shrink-0 rounded px-1 text-[0.625rem] font-bold whitespace-nowrap"
                          style={{ backgroundColor: "#e0e7ff", color: "#3730a3" }}
                        >
                          יבוש · מנה אחת
                        </span>
                      )}
                    </div>
                    {(d.dose || d.method || d.default_injections) && (
                      <div
                        className="truncate text-[0.6875rem] leading-tight"
                        style={{ color: "#64748b" }}
                      >
                        {[
                          d.dose,
                          parseInt(String(d.default_injections || ""), 10) > 0
                            ? `${parseInt(String(d.default_injections), 10)}×${parseInt(String(d.per_day || "1"), 10) || 1}/יום`
                            : "",
                          d.method,
                        ]
                          .filter(Boolean)
                          .join(" · ")}
                      </div>
                    )}
                  </div>
                  {active && (
                    <Check className="w-4 h-4 shrink-0" style={{ color: "#2B4C7E" }} strokeWidth={3} />
                  )}
                </div>
              );
            })}
          </div>
        )}
      </PopoverContent>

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
            className="flex items-center justify-center overflow-hidden rounded-lg border"
            style={{ borderColor: "#e2e8f0", backgroundColor: "#ffffff" }}
          >
            {zoom && zoom.info_url && (
              <Image
                src={zoom.info_url}
                fittingType="fit"
                alt={zoom.name || ""}
                className="w-full max-h-[60vh] object-contain"
              />
            )}
          </div>
          <button
            type="button"
            onClick={() => setZoom(null)}
            className="w-full rounded-lg font-bold text-[0.9375rem] transition active:scale-[0.98]"
            style={{
              minHeight: 44,
              backgroundColor: "#2563EB",
              color: "#000000",
              fontFamily: "var(--font-heading)",
            }}
          >
            {inDeviceLang(AT.close, lang)}
          </button>
        </DialogContent>
      </Dialog>
    </Popover>
  );
}

// Drug image from the catalog; a neutral placeholder when it has none.
function DrugThumb({ drug, size = 40, onZoom }) {
  const url = drug && drug.info_url;
  const boxStyle = {
    width: size,
    height: size,
    borderColor: "#e2e8f0",
    backgroundColor: "#f8fafc",
  };

  if (!url || !onZoom) {
    return (
      <div
        className="shrink-0 overflow-hidden rounded-md border flex items-center justify-center"
        style={boxStyle}
      >
        {url ? (
          <Image
            src={url}
            fittingType="fit"
            alt=""
            className="w-full h-full object-contain"
          />
        ) : (
          <Pill className="w-1/2 h-1/2" style={{ color: "#cbd5e1" }} />
        )}
      </div>
    );
  }

  return (
    <button
      type="button"
      aria-label={drug?.name || ""}
      onClick={(e) => {
        // zoom instead of selecting the drug — the row stays clickable as before
        e.stopPropagation();
        if (onZoom) onZoom(drug);
      }}
      className="shrink-0 overflow-hidden rounded-md border flex items-center justify-center active:scale-95 transition"
      style={boxStyle}
    >
      <Image
        src={url}
        fittingType="fit"
        alt=""
        className="w-full h-full object-contain pointer-events-none"
      />
    </button>
  );
}