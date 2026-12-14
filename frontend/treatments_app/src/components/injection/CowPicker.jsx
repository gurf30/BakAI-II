import React, { useEffect, useRef, useState } from "react";
import { ChevronDown, Search } from "lucide-react";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Command,
  CommandGroup,
  CommandInput,
  CommandItem,
} from "@/components/ui/command";
import { AT, inDeviceLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";
import TrilingualText from "./TrilingualText";

// Searchable cow number picker over the herd (AllowedCow). Matching is an exact
// substring on the typed query — cmdk's fuzzy filter confused users (typing
// "1477" showed nearby numbers instead of 1477 itself).
export default function CowPicker({ cows = [], value, onChange, rtl }) {
  const { lang } = useLang();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const listRef = useRef(null);

  const visible = query.trim()
    ? cows.filter((c) => String(c).includes(query.trim()))
    : cows;

  useEffect(() => {
    if (listRef.current) listRef.current.scrollTop = 0;
  }, [query]);

  const typed = query.trim();
  const showTyped = typed !== "" && !cows.includes(typed);

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="w-full flex items-center justify-between rounded-lg border px-3 min-h-11 py-1.5 text-sm font-semibold"
          style={{
            backgroundColor: "#ffffff",
            borderColor: "#cbd5e1",
            color: "#0f172a",
            fontFamily: "var(--font-body)",
          }}
        >
          {value || (
            <span
              className="text-[0.6875rem] font-semibold leading-tight"
              style={{ color: "#94a3b8" }}
            >
              <TrilingualText stack t={AT.chooseCow} />
            </span>
          )}
          <ChevronDown className="w-4 h-4 shrink-0" style={{ color: "#64748b" }} />
        </button>
      </PopoverTrigger>
      <PopoverContent dir={rtl ? "rtl" : "ltr"} className="w-[min(92vw,22rem)] p-0" align="start">
        <Command shouldFilter={false}>
          <div className="flex items-center gap-2 border-b px-3" style={{ borderColor: "#e2e8f0" }}>
            <Search className="w-4 h-4 shrink-0" style={{ color: "#94a3b8" }} />
            <CommandInput
              placeholder={inDeviceLang(AT.searchCow, lang)}
              value={query}
              onValueChange={setQuery}
              className="flex-1"
            />
          </div>
          {showTyped && (
            <CommandGroup className="border-b" style={{ borderColor: "#e2e8f0" }}>
              <CommandItem
                value={typed}
                onSelect={() => {
                  onChange(typed);
                  setOpen(false);
                }}
                className="text-sm font-semibold"
              >
                {typed}
              </CommandItem>
            </CommandGroup>
          )}
          {visible.length === 0 ? (
            <div className="py-6 text-center text-sm" style={{ color: "#94a3b8" }}>
              <TrilingualText t={AT.noCows} />
            </div>
          ) : (
            <CommandGroup ref={listRef} className="max-h-64 overflow-y-auto">
              {visible.map((c) => (
                <CommandItem
                  key={c}
                  value={c}
                  onSelect={(v) => {
                    onChange(v || c);
                    setOpen(false);
                  }}
                  className="text-sm font-semibold"
                >
                  {c}
                </CommandItem>
              ))}
            </CommandGroup>
          )}
        </Command>
      </PopoverContent>
    </Popover>
  );
}