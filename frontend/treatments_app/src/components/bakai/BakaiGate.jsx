import React, { useState, useEffect } from "react";
import { KeyRound, LogIn, Building2 } from "lucide-react";
import { Image } from "@/components/ui/image";
import { BAKAI_LOGO_192 } from "@/lib/brandLogo";
import { gateErrorKey, getDeviceFarm, loginWithCode } from "@/lib/bakaiLogin";
import { farmLabel, getUrlFarm } from "@/lib/farm";
import { useAccessGate } from "@/lib/AccessGateContext";
import { useLang } from "@/lib/LanguageContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { APP_VERSION } from "@/lib/version";
import LanguageBar from "@/components/injection/LanguageBar";
import FontSizeControl from "@/components/injection/FontSizeControl";
import CodeBoxes from "./CodeBoxes";

// Full-screen Bakai farm gate (v4.0).
// A device without a farm is set up once (farm number + code); after that the
// device is locked to its farm and every opening asks for the code only.
export default function BakaiGate() {
  const { unlock, notice, clearNotice } = useAccessGate();
  const { lang } = useLang();
  const urlFarm = getUrlFarm();
  const boundFarm = urlFarm || getDeviceFarm();
  const setup = !boundFarm;

  const [farm, setFarm] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const g = T.gate;
  const tx = (key) => g[key][lang] || g[key].he;

  const submit = async (rawCode) => {
    const entered = String(rawCode || code || "").replace(/\D/g, "");
    if (busy) return;
    if (setup && !/^\d{5,7}$/.test(farm)) {
      setError(tx("farmInvalid"));
      return;
    }
    if (entered.length !== 6) {
      setError(tx("wrong"));
      return;
    }
    setError("");
    setBusy(true);
    try {
      const session = await loginWithCode({
        code: entered,
        farmId: setup ? farm : boundFarm,
        enforceUrlFarm: urlFarm || "",
      });
      unlock(session);
    } catch (e) {
      if (e?.code === "farmDenied" && e?.message) setError(e.message);
      else setError(tx(gateErrorKey(e?.code)));
    } finally {
      setBusy(false);
    }
  };

  // the code-only screen verifies itself as soon as all six digits are in
  useEffect(() => {
    if (setup || code.length !== 6) return;
    submit(code);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [code, setup]);

  const handleCode = (next) => {
    setCode(next);
    if (error) setError("");
    if (notice) clearNotice();
  };

  return (
    <div
      dir={isRtlLang(lang) ? "rtl" : "ltr"}
      className="min-h-screen flex flex-col"
      style={{ backgroundColor: "#F7F5EF", fontFamily: "var(--font-body)" }}
    >
      <header dir="ltr" className="shrink-0 text-white" style={{ backgroundColor: "#1B365D" }}>
        <div className="flex flex-wrap items-center gap-2 px-3 py-2">
          <FontSizeControl />
          <div className="flex items-center gap-2 min-w-0 grow basis-[120px]">
            <KeyRound className="w-5 h-5 shrink-0" style={{ color: "#93C5FD" }} />
            <h1
              dir={isRtlLang(lang) ? "rtl" : "ltr"}
              className="flex-1 min-w-0 truncate font-bold text-[1.0625rem] leading-tight"
              style={{ fontFamily: "var(--font-heading)" }}
            >
              {T.appTitle[lang] || T.appTitle.he}
            </h1>
            <span
              dir="ltr"
              className="shrink-0 text-[0.5625rem] font-bold leading-none rounded px-1 py-0.5"
              style={{ color: "rgba(255,255,255,0.75)", backgroundColor: "rgba(255,255,255,0.12)" }}
            >
              {APP_VERSION}
            </span>
          </div>
          <div className="flex items-center gap-2 ml-auto">
            <LanguageBar />
          </div>
        </div>
        {!setup && (
          <div
            className="flex items-center gap-1.5 px-3 py-1 text-[0.6875rem] font-bold"
            style={{ borderTop: "1px solid rgba(255,255,255,0.18)", color: "#E7EEF6" }}
          >
            <Building2 className="w-3 h-3 shrink-0" strokeWidth={2.5} />
            <span dir="ltr">{farmLabel(boundFarm)}</span>
          </div>
        )}
      </header>

      <main className="flex-1 flex items-start justify-center px-4 pt-8">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            submit(code);
          }}
          className="relative overflow-hidden w-full max-w-sm rounded-xl bg-white shadow-sm border p-5 pr-6"
          style={{ borderColor: "#e5e7eb" }}
        >
          <span
            aria-hidden="true"
            className="absolute inset-y-0 left-0 w-1.5"
            style={{ backgroundColor: "#2563EB" }}
          />

          <div className="flex justify-center">
            <Image
              src={BAKAI_LOGO_192}
              fittingType="fill"
              alt=""
              className="rounded-full"
              style={{ width: 88, height: 88 }}
            />
          </div>

          <h2
            className="text-center font-bold text-[1.125rem] leading-tight mt-3"
            style={{ color: "#1f2937", fontFamily: "var(--font-heading)" }}
          >
            {tx(setup ? "setupTitle" : "title")}
          </h2>
          <p className="text-center text-[0.8125rem] mt-1" style={{ color: "#6b7280" }}>
            {tx(setup ? "setupInstruction" : "instruction")}
          </p>

          {setup && (
            <div className="mt-4">
              <label
                htmlFor="bakai-farm"
                className="block text-[0.8125rem] font-bold mb-1"
                style={{ color: "#374151" }}
              >
                {tx("farmNumber")}
              </label>
              <input
                id="bakai-farm"
                type="text"
                inputMode="numeric"
                autoComplete="off"
                value={farm}
                onChange={(e) => {
                  setFarm(e.target.value.replace(/\D/g, "").slice(0, 7));
                  if (error) setError("");
                }}
                placeholder={tx("farmPlaceholder")}
                className="w-full h-12 rounded-lg border-2 border-gray-200 px-3 text-lg font-bold focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/20"
                style={{ color: "#1f2937", fontFamily: "var(--font-heading)" }}
              />
            </div>
          )}

          <div className="mt-4 flex justify-center">
            <CodeBoxes
              value={code}
              onChange={handleCode}
              disabled={busy}
              ariaLabel={tx("title")}
            />
          </div>

          {(error || notice) && (
            <div className="mt-2 text-center text-[0.8125rem] font-bold" style={{ color: notice === "farm_mismatch" && !error ? "#92400e" : "#dc2626" }}>
              {error || (notice === "farm_mismatch"
                ? `קישור זה מוגבל לרפת ${boundFarm}. המכשיר מחובר לרפת אחרת — הזן קוד גישה של רפת ${boundFarm} (או מנהל-על).`
                : tx("denied"))}
            </div>
          )}

          <button
            type="submit"
            disabled={busy || code.length < 6}
            className="mt-4 w-full flex items-center justify-center gap-2 rounded-lg font-bold text-[0.9375rem] transition active:scale-[0.98] disabled:opacity-60"
            style={{
              height: 48,
              backgroundColor: "#2563EB",
              color: "#000000",
              fontFamily: "var(--font-heading)",
            }}
          >
            <LogIn className="w-4 h-4" />
            {busy ? tx("verifying") : tx(setup ? "setupSubmit" : "submit")}
          </button>
        </form>
      </main>
    </div>
  );
}