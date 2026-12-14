import React, { createContext, useContext, useEffect, useState } from "react";
import { getDeviceLang, normalizeLang, isRtlLang, LANG_KEY } from "@/lib/injectionTranslations";

// App-wide display language (he / th / ml), chosen in the floating language bar.
// Persisted to the same key the ?lang= override uses, so translation helpers
// (inDeviceLang, tri, translateTreatmentType) follow the selection too.
const LanguageContext = createContext({ lang: "he", setLang: () => {} });

export function LanguageProvider({ children }) {
  const [lang, setLangState] = useState("he");

  useEffect(() => {
    setLangState(getDeviceLang());
  }, []);

  // global direction follows the selected language (Hebrew RTL, EN/TH LTR)
  useEffect(() => {
    document.documentElement.dir = isRtlLang(lang) ? "rtl" : "ltr";
  }, [lang]);

  const setLang = (value) => {
    const code = normalizeLang(value, true);
    try {
      localStorage.setItem(LANG_KEY, code);
    } catch (e) {}
    setLangState(code);
  };

  return (
    <LanguageContext.Provider value={{ lang, setLang }}>
      {children}
    </LanguageContext.Provider>
  );
}

export function useLang() {
  return useContext(LanguageContext);
}