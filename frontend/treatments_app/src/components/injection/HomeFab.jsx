import React from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Home as HomeIcon } from "lucide-react";
import { useLang } from "@/lib/LanguageContext";
import { T } from "@/lib/injectionTranslations";

// G-Standard floating home button — bottom-right. Gray and inert on the main
// screen ("you are home"), green and tappable everywhere else.
export default function HomeFab() {
  const { lang } = useLang();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const isHome = pathname === "/";
  const label = T.home[lang] || T.home.he;

  return (
    <button
      type="button"
      disabled={isHome}
      onClick={() => navigate("/")}
      aria-label={label}
      title={label}
      className="no-print fixed z-50 flex items-center justify-center rounded-full shadow-lg transition"
      style={{
        bottom: 16,
        right: 16,
        width: 52,
        height: 52,
        backgroundColor: isHome ? "#cbd5e1" : "#2563EB",
        color: "#ffffff",
        cursor: isHome ? "default" : "pointer",
      }}
    >
      <HomeIcon className="w-6 h-6" strokeWidth={2.5} />
    </button>
  );
}