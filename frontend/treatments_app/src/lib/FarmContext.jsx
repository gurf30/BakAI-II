import React, { createContext, useContext, useEffect, useMemo, useState } from "react";
import { DEFAULT_FARM_ID, farmLabel, getFarmId, getUrlFarm } from "@/lib/farm";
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

// If the URL carries ?farm=XXXX, lock onto that farm strictly instead of falling back to Gorfinkel.
function resolveFarm() {
  const fromUrl = getUrlFarm();
  if (fromUrl) {
    setActiveFarm(fromUrl);
    return fromUrl;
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