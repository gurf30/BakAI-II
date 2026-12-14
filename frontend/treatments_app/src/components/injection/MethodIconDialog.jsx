import React from "react";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Image } from "@/components/ui/image";
import TrilingualText from "@/components/injection/TrilingualText";
import { T, TREATMENT_METHODS, isRtlLang } from "@/lib/injectionTranslations";
import { useLang } from "@/lib/LanguageContext";

// Enlarged treatment-method icon with a caption in the selected language.
// Opens when the small method icon on a task card is tapped.
export default function MethodIconDialog({ open, onOpenChange, iconUrl, treatmentType }) {
  const { lang } = useLang();
  if (!iconUrl) return null;
  const entry = TREATMENT_METHODS[String(treatmentType || "").trim()];
  const caption = (entry && entry[lang]) || treatmentType;
  const isRtl = lang === "he";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        dir={isRtlLang(lang) ? "rtl" : "ltr"}
        className="max-w-[92vw] sm:max-w-xs max-h-[88vh] overflow-y-auto p-4 gap-3"
      >
        <DialogTitle className="sr-only">{treatmentType}</DialogTitle>

        <div className="text-center text-[0.625rem] font-bold leading-tight" style={{ color: "#64748b" }}>
          <TrilingualText t={T.treatmentType} />
        </div>

        {/* enlarged icon */}
        <div
          className="flex items-center justify-center rounded-xl border-2 p-3"
          style={{ backgroundColor: "#f0fdfa", borderColor: "#99f6e4" }}
        >
          <Image src={iconUrl} fittingType="fit" className="w-44 h-44" />
        </div>

        {/* caption in the selected language */}
        <div className="text-center">
          <div
            dir={isRtl ? "rtl" : "ltr"}
            className="text-lg font-bold leading-snug"
            style={{
              color: isRtl ? "#064e3b" : "#334155",
              fontFamily: "var(--font-heading)",
            }}
          >
            {caption}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}