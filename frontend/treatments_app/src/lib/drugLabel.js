// drug label: "RIMADYL-18CC" for injections (append CC if missing), plain name otherwise
export function drugLabelFor(drug, method, doseOverride) {
  if (!drug) return "";
  const isInjection = (method || "").includes("הזרקה");
  let doseStr = String(doseOverride ?? drug.dose ?? "").trim().toUpperCase();
  if (isInjection && doseStr && !doseStr.includes("CC")) doseStr += "CC";
  return isInjection && doseStr
    ? `${drug.name.toUpperCase()}-${doseStr}`
    : drug.name.toUpperCase();
}