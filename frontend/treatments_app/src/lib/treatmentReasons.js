// Fixed Noa diagnosis codes (table 875) for the quick reasons offered in
// "add treatment". "אחר" has no fixed code — it is picked from NoaDiagnosis.
export const REASONS = [
  { he: "צליעה", key: "reasonLameness", code: 179, name: "צליעה" },
  { he: "דלקת עטין", key: "reasonMastitis", code: 310, name: "ד.עטין קלינית" },
  { he: "חשד לקדחת 3 ימים", key: "reasonMilkFever", code: 438, name: "חשד לקדחת 3 הימים" },
  { he: "חלשה", key: "reasonWeak", code: 999, name: "כללי" },
  { he: "אחר", key: "reasonOther", code: null, name: null },
];

// Lameness legs — the code and the name recorded for each one.
export const LEGS = [
  { id: "ai", label: 'א"י', code: 390, name: 'צליעה א"י' },
  { id: "ash", label: 'א"ש', code: 391, name: 'צליעה א"ש' },
  { id: "ki", label: 'ק"י', code: 392, name: 'צליעה ק"י' },
  { id: "ksh", label: 'ק"ש', code: 393, name: 'צליעה ק"ש' },
  { id: "general", label: "כללי", code: 179, name: "צליעה" },
];

export const DEFAULT_LEG = "general";

// Resolves the Noa code/name written on every row of a manual treatment.
export function resolveReason(reasonHe, legId, diag) {
  if (!reasonHe) return null;
  if (reasonHe === "אחר") {
    return diag && diag.code ? { code: diag.code, name: diag.name, leg: null } : null;
  }
  if (reasonHe === "צליעה") {
    const leg = LEGS.find((l) => l.id === legId) || LEGS[LEGS.length - 1];
    return { code: leg.code, name: leg.name, leg: leg.label };
  }
  const r = REASONS.find((x) => x.he === reasonHe);
  return r ? { code: r.code, name: r.name, leg: null } : null;
}