import React from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Home as HomeIcon, LayoutGrid } from "lucide-react";
import { useLang } from "@/lib/LanguageContext";
import { T } from "@/lib/injectionTranslations";
import { useAccessGate } from "@/lib/AccessGateContext";
import { getUrlFarm } from "@/lib/farm";
import { getDeviceFarm } from "@/lib/bakaiLogin";

// G-Standard floating bottom buttons:
// - App Home (right: 16): gray and inert on the main screen, cobalt everywhere else.
// - Portal Hub (right: 76): Deep Teal, routes farm_worker -> /app/worker/, managers -> /.
export default function HomeFab() {
  const { lang } = useLang();
  const { role } = useAccessGate();
  const navigate = useNavigate();
  const { pathname } = useLocation();
  const isHome = pathname === "/";
  const label = T.home[lang] || T.home.he;
  const portalLabel =
    role === "farm_worker"
      ? (lang === "en" ? "Worker Portal" : "פורטל עובדים")
      : (lang === "en" ? "Main Portal" : "פורטל בקאי-II");

  const goToPortal = () => {
    const rawFarm = getUrlFarm() || getDeviceFarm() || "";
    const fid = rawFarm === "320013" ? "0320013" : rawFarm;
    if (role === "farm_worker") {
      window.location.href = `/app/worker/${fid ? `?farm=${encodeURIComponent(fid)}` : ""}`;
    } else {
      window.location.href = `/${fid ? `?farm=${encodeURIComponent(fid)}` : ""}`;
    }
  };

  return (
    <>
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

      <button
        type="button"
        onClick={goToPortal}
        aria-label={portalLabel}
        title={portalLabel}
        className="no-print fixed z-50 flex flex-col items-center justify-center rounded-full shadow-lg transition active:scale-95"
        style={{
          bottom: 16,
          right: 76,
          width: 52,
          height: 52,
          backgroundColor: "#0F766E",
          color: "#ffffff",
          cursor: "pointer",
          gap: 2,
          paddingTop: 2,
        }}
      >
        <LayoutGrid className="w-5 h-5" strokeWidth={2.3} />
        <span style={{ fontSize: 9, fontWeight: 900, lineHeight: 1 }}>פורטל</span>
      </button>
    </>
  );
}
