import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { getUrlFarm, normalizeFarmId } from "@/lib/farm";
import {
  getDeviceFarm,
  getValidSession,
  isAdminMode,
  restoreBakAISession,
  setActiveFarm,
  signOut,
} from "@/lib/bakaiLogin";

const AccessGateContext = createContext({
  status: "checking",
  unlocked: false,
  checking: true,
  role: "",
  userLabel: "",
  isAdmin: false,
  canEdit: false,
  canDelete: false,
  adminMode: false,
  notice: "",
  unlock: () => {},
  lock: () => {},
  clearNotice: () => {},
});

function sessionMatchesUrlFarm(s, urlFarm) {
  if (!s) return false;
  if (!urlFarm) return true;
  if (s.role === "super_admin") return true;
  return normalizeFarmId(s.farm_id) === urlFarm;
}

export function AccessGateProvider({ children }) {
  const urlFarm = getUrlFarm();
  const [session, setSession] = useState(() => {
    const cur = getValidSession();
    return sessionMatchesUrlFarm(cur, urlFarm) ? cur : null;
  });
  const [checking, setChecking] = useState(true);
  const [adminMode, setAdminMode] = useState(() => isAdminMode());
  const [notice, setNotice] = useState("");

  useEffect(() => {
    let alive = true;
    restoreBakAISession(urlFarm)
      .then((fresh) => {
        if (!alive) return;
        if (fresh && fresh.mismatch) {
          setSession(null);
          setAdminMode(false);
          setNotice("farm_mismatch");
          return;
        }
        if (fresh) {
          setSession(fresh);
          setAdminMode(fresh.role === "super_admin");
        }
      })
      .finally(() => {
        if (alive) setChecking(false);
      });
    return () => {
      alive = false;
    };
  }, [urlFarm]);

  useEffect(() => {
    if (urlFarm) setActiveFarm(urlFarm);
    else if (session?.farm_id) setActiveFarm(session.farm_id);
  }, [session, urlFarm]);

  useEffect(() => {
    const onDenied = () => {
      signOut();
      setSession(null);
      setAdminMode(false);
      setNotice("denied");
    };
    window.addEventListener("farm-access-denied", onDenied);
    return () => window.removeEventListener("farm-access-denied", onDenied);
  }, []);

  const unlock = useCallback((next) => {
    setSession(next || null);
    setAdminMode(next?.role === "super_admin");
    setNotice("");
  }, []);

  const lock = useCallback(() => {
    signOut();
    setSession(null);
    setAdminMode(false);
    setNotice("");
  }, []);

  const clearNotice = useCallback(() => setNotice(""), []);

  const role = session?.role || "";
  const isAdmin = role === "super_admin" || role === "farm_admin";
  const canEdit = isAdmin || role === "farm_worker";
  const canDelete = isAdmin;

  return (
    <AccessGateContext.Provider
      value={{
        status: checking ? "checking" : session ? "unlocked" : "locked",
        unlocked: !!session,
        checking,
        role,
        userLabel: session?.label || "",
        isAdmin,
        canEdit,
        canDelete,
        adminMode,
        notice,
        unlock,
        lock,
        clearNotice,
      }}
    >
      {children}
    </AccessGateContext.Provider>
  );
}

export function useAccessGate() {
  return useContext(AccessGateContext);
}
