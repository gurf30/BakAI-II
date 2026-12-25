import React, { useState } from "react";
import { Outlet } from "react-router-dom";
import AppHeader from "./AppHeader";
import NavTabs from "./NavTabs";
import HomeFab from "./HomeFab";
import AddTreatmentFab from "./AddTreatmentFab";
import AddTreatmentDialog from "./AddTreatmentDialog";
import { useLang } from "@/lib/LanguageContext";
import { useAccessGate } from "@/lib/AccessGateContext";
import { isRtlLang } from "@/lib/injectionTranslations";
import { SelectedDateProvider } from "@/lib/SelectedDateContext";

// G-Standard shell shared by every screen: header, tabs, floating buttons.
export default function InjectionLayout() {
  const { lang } = useLang();
  const { canEdit } = useAccessGate();
  const [addOpen, setAddOpen] = useState(false);

  return (
    <SelectedDateProvider>
      <div
        dir={isRtlLang(lang) ? "rtl" : "ltr"}
        className="min-h-screen flex flex-col"
        style={{ backgroundColor: "#F7F5EF", fontFamily: "var(--font-body)" }}
      >
        <AppHeader />
        <NavTabs />

        <div className="flex-1 pb-24">
          <Outlet />
        </div>

        <HomeFab />
        {canEdit && (
          <>
            <AddTreatmentFab onClick={() => setAddOpen(true)} />
            <AddTreatmentDialog
              open={addOpen}
              onOpenChange={setAddOpen}
              onSaved={() => window.dispatchEvent(new Event("injection-tasks-changed"))}
            />
          </>
        )}
      </div>
    </SelectedDateProvider>
  );
}