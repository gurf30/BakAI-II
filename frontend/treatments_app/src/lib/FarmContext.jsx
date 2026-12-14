import React, { createContext, useContext, useEffect, useMemo, useState } from "react";
import { DEFAULT_FARM_ID, farmLabel, getFarmId } from "@/lib/farm";
import {
  getDeviceFarm,
  getValidSession,
  isAdminMode,
  setActiveFarm,
} from "@/lib/bakaiLogin";

const FarmContext = createContext({
  farmId: DEFAULT_FARM_ID,
  farmLabel: farmLabel(DEFAULT_FARM_ID),
});

// Only admin mode may show another farm: a ?farm= selection is honoured there
// and dropped otherwise, because the device stays bound to its own farm.
function resolveFarm() {
  let fromUrl = "";
  try {
    fromUrl = (new URLSearchParams(window.location.search).get("farm") || "").trim();
  } catch {
    fromUrl = "";
  }

  if (fromUrl && isAdminMode()) {
    setActiveFarm(fromUrl);
    return fromUrl;
  }

  if (fromUrl) {
    try {
      const url = new URL(window.location.href);
      url.searchParams.delete("farm");
      window.history.replaceState({}, "", url.toString());
    } catch {
      /* ignore */
    }
  }

  if (!isAdminMode()) {
    const bound = getValidSession()?.farm_id || getDeviceFarm();
    if (bound) {
      setActiveFarm(bound);
      return bound;
    }
  }

  return getFarmId();
}

export function FarmProvider({ children }) {
  const [farmId, setFarmId] = useState(resolveFarm);

  useEffect(() => {
    const sync = () => setFarmId(getFarmId());
    window.addEventListener("farm-identity-changed", sync);
    return () => window.removeEventListener("farm-identity-changed", sync);
  }, []);

  const value = useMemo(() => ({ farmId, farmLabel: farmLabel(farmId) }), [farmId]);

  return <FarmContext.Provider value={value}>{children}</FarmContext.Provider>;
}

export function useFarm() {
  return useContext(FarmContext);
}