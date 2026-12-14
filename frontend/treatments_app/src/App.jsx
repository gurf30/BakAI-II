import { Toaster } from "@/components/ui/toaster";
import { QueryClientProvider } from "@tanstack/react-query";
import { queryClientInstance } from "@/lib/query-client";
import { BrowserRouter as Router, Route, Routes, Navigate } from "react-router-dom";
import Home from "@/pages/Home";
import Done from "@/pages/Done";
import DoneDay from "@/pages/DoneDay";
import Rules from "@/pages/Rules";
import Gantt from "@/pages/Gantt";
import InjectionLayout from "@/components/injection/InjectionLayout";
import { AuthProvider } from "@/lib/AuthContext";
import { LanguageProvider } from "@/lib/LanguageContext";
import { FarmProvider } from "@/lib/FarmContext";
import { AccessGateProvider, useAccessGate } from "@/lib/AccessGateContext";
import BakaiGate from "@/components/bakai/BakaiGate";

function GatedApp() {
  const { unlocked, status } = useAccessGate();
  if (status === "checking") {
    return (
      <div className="fixed inset-0 flex items-center justify-center bg-slate-50">
        <div className="w-8 h-8 border-4 border-slate-200 border-t-emerald-700 rounded-full animate-spin" />
      </div>
    );
  }
  if (!unlocked) return <BakaiGate />;
  return (
    <Router basename="/app/treatments">
      <Routes>
        <Route element={<InjectionLayout />}>
          <Route path="/" element={<Home />} />
          <Route path="/done" element={<Done />} />
          <Route path="/done/:date" element={<DoneDay />} />
          <Route path="/rules" element={<Rules />} />
          <Route path="/gantt" element={<Gantt />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </Router>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <LanguageProvider>
        <QueryClientProvider client={queryClientInstance}>
          <FarmProvider>
            <AccessGateProvider>
              <GatedApp />
              <Toaster />
            </AccessGateProvider>
          </FarmProvider>
        </QueryClientProvider>
      </LanguageProvider>
    </AuthProvider>
  );
}
