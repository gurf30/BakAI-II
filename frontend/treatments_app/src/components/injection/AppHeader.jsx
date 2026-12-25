import React, { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { ArrowLeft, LayoutGrid, LogOut } from "lucide-react";
import { Image } from "@/components/ui/image";
import { BAKAI_LOGO_192 } from "@/lib/brandLogo";
import { useLang } from "@/lib/LanguageContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { T, isRtlLang } from "@/lib/injectionTranslations";
import { APP_VERSION } from "@/lib/version";
import AppsDialog from "./AppsDialog";
import FarmChip from "./FarmChip";
import LanguageBar from "./LanguageBar";
import FontSizeControl from "./FontSizeControl";

// G-Standard header — one single row: back (inner screens) · app icon + name ·
// language bar (fixed position in every language) · "go to" apps menu.
export default function AppHeader() {
  const { lang } = useLang();
  const { lock } = useAccessGate();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const [appsOpen, setAppsOpen] = useState(false);
  const isHome = pathname === "/";

  const goBack = () => {
    if (window.history.length > 1) navigate(-1);
    else navigate("/");
  };

  return (
    <header dir="ltr" className="no-print shrink-0 text-white" style={{ backgroundColor: "#1B365D" }}>
      <div className="flex flex-wrap items-center gap-1 px-2 py-1.5">
        <FontSizeControl />
        {!isHome && (
          <button
            type="button"
            onClick={goBack}
            aria-label={T.back[lang] || T.back.he}
            title={T.back[lang] || T.back.he}
            className="shrink-0 flex items-center justify-center rounded-lg transition active:scale-95"
            style={{ width: 32, height: 32, backgroundColor: "rgba(255,255,255,0.12)" }}
          >
            <ArrowLeft className="w-4 h-4" />
          </button>
        )}

        <div className="flex items-center gap-1.5 min-w-0 grow basis-[140px]">
          <Image
            src={BAKAI_LOGO_192}
            fittingType="fill"
            alt="BakAI-II"
            className="shrink-0 rounded-full bg-white p-0.5"
            style={{ width: 38, height: 38 }}
          />
          <h1
            dir={isRtlLang(lang) ? "rtl" : "ltr"}
            className="truncate font-bold text-[0.9375rem] leading-tight"
            style={{ fontFamily: "var(--font-heading)" }}
          >
            {T.appTitle[lang] || T.appTitle.he}
          </h1>
          <span
            dir="ltr"
            className="shrink-0 text-[0.5625rem] font-bold leading-none rounded px-1.5 py-0.5"
            style={{ color: "#E7EEF6", backgroundColor: "rgba(255,255,255,0.18)" }}
          >
            BakAI-II
          </span>
          <span
            dir="ltr"
            className="shrink-0 text-[0.5625rem] font-bold leading-none rounded px-1 py-0.5"
            style={{ color: "rgba(255,255,255,0.75)", backgroundColor: "rgba(255,255,255,0.12)" }}
          >
            {APP_VERSION}
          </span>
        </div>

        <div className="flex items-center gap-1 ml-auto">
        <LanguageBar />

        <button
          type="button"
          onClick={lock}
          aria-label="יציאה"
          title="יציאה"
          className="shrink-0 flex items-center justify-center rounded-md transition active:scale-95"
          style={{ width: 28, height: 28, backgroundColor: "rgba(255,255,255,0.12)" }}
        >
          <LogOut className="w-3.5 h-3.5" />
        </button>

        <button
          type="button"
          onClick={() => setAppsOpen(true)}
          aria-label={T.goTo[lang] || T.goTo.he}
          title={T.goTo[lang] || T.goTo.he}
          className="shrink-0 flex items-center justify-center rounded-lg transition active:scale-95"
          style={{ width: 32, height: 32, backgroundColor: "rgba(255,255,255,0.12)" }}
        >
          <LayoutGrid className="w-4 h-4" />
        </button>
        </div>
      </div>

      <FarmChip />

      <AppsDialog open={appsOpen} onOpenChange={setAppsOpen} />
    </header>
  );
}