import React, { useMemo, useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import { Command, CommandInput, CommandItem } from "@/components/ui/command";

// Picks a real diagnosis out of Noa's catalog (NoaDiagnosis, in_use=true).
// Free search runs on search_key, so both the code and the name match.
export default function NoaDiagnosisPicker({
  diagnoses,
  value,
  onSelect,
  rtl,
  placeholder,
  searchPlaceholder,
  emptyText,
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");

  const groups = useMemo(() => {
    const q = query.trim();
    const filtered = (diagnoses || []).filter(
      (d) =>
        !q ||
        String(d.search_key || "").includes(q) ||
        String(d.code || "").includes(q) ||
        String(d.name || "").includes(q)
    );
    const map = new Map();
    filtered.forEach((d) => {
      const topic = d.topic || "—";
      if (!map.has(topic)) map.set(topic, []);
      map.get(topic).push(d);
    });
    return Array.from(map.entries())
      .sort((a, b) => a[0].localeCompare(b[0], "he"))
      .map(([topic, list]) => ({
        topic,
        list: [...list].sort((a, b) => (a.code || 0) - (b.code || 0)),
      }));
  }, [diagnoses, query]);

  const close = () => {
    setQuery("");
    setOpen(false);
  };

  return (
    <Popover open={open} onOpenChange={(o) => (o ? setOpen(true) : close())}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="w-full flex items-center justify-between gap-2 rounded-lg border px-3 min-h-11 py-1.5 text-sm font-semibold"
          style={{
            backgroundColor: "#ffffff",
            borderColor: "#cbd5e1",
            color: value ? "#0f172a" : "#94a3b8",
            fontFamily: "var(--font-body)",
          }}
        >
          <span className="min-w-0 truncate">
            {value ? `${value.name} · ${value.code}` : placeholder}
          </span>
          <ChevronDown className="w-4 h-4 shrink-0" style={{ color: "#64748b" }} />
        </button>
      </PopoverTrigger>
      <PopoverContent
        dir={rtl ? "rtl" : "ltr"}
        className="w-[min(92vw,22rem)] p-0"
        align="start"
      >
        <Command shouldFilter={false}>
          <div className="flex items-center gap-2 border-b px-3" style={{ borderColor: "#e2e8f0" }}>
            <Search className="w-4 h-4 shrink-0" style={{ color: "#94a3b8" }} />
            <CommandInput
              placeholder={searchPlaceholder}
              value={query}
              onValueChange={setQuery}
              className="flex-1"
            />
          </div>
          <div className="max-h-64 overflow-y-auto">
            {groups.length === 0 ? (
              <div className="py-6 text-center text-sm" style={{ color: "#94a3b8" }}>
                {emptyText}
              </div>
            ) : (
              groups.map((g) => (
                <div key={g.topic} className="py-1">
                  <div
                    className="px-3 py-1 text-[0.625rem] font-bold"
                    style={{ color: "#64748b", backgroundColor: "#f8fafc" }}
                  >
                    {g.topic}
                  </div>
                  {g.list.map((d) => {
                    const selected = value && value.code === d.code;
                    return (
                      <CommandItem
                        key={`${d.code}-${d.name}`}
                        value={`${d.code}-${d.name}`}
                        onSelect={() => {
                          onSelect(d);
                          close();
                        }}
                        className="text-sm font-semibold"
                        style={selected ? { backgroundColor: "#EFF4FA", color: "#2B4C7E" } : undefined}
                      >
                        <span className="flex-1 min-w-0 truncate">{d.name}</span>
                        <span className="shrink-0 text-[0.6875rem] font-bold" style={{ color: "#64748b" }}>
                          {d.code}
                        </span>
                      </CommandItem>
                    );
                  })}
                </div>
              ))
            )}
          </div>
        </Command>
      </PopoverContent>
    </Popover>
  );
}