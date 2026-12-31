import { CS } from "@/lib/cowSummaryTranslations";
import { T } from "@/lib/injectionTranslations";
import { translateDiagnosis } from "@/lib/diagnosisTranslations";
import { fmtDate } from "@/lib/cowTreatments";

// Builds the sentence list that is read aloud for a cow summary.
export function buildCowSpeech(cowNumber, data, lang) {
  const l = (t) => t[lang] || t.he;
  const parts = [`${l(T.cowNumber)} ${cowNumber}`];
  if (!data) return parts.join(". ");

  const { profile, diagnoses, stats } = data;
  if (profile.group) parts.push(`${l(CS.group)} ${profile.group}`);
  if (profile.lactation != null) parts.push(`${l(CS.lactation)} ${profile.lactation}`);
  if (profile.daysInMilk != null) parts.push(`${l(CS.daysInMilk)} ${profile.daysInMilk}`);

  const d = diagnoses[0];
  if (d) {
    const diagText = translateDiagnosis(d.diagnosis, lang);
    const treatText = d.treatment ? translateDiagnosis(d.treatment, lang) : "";
    const detail = [treatText && `${l(CS.treatment)} ${treatText}`, d.drug && `${l(T.drug)} ${d.drug}`]
      .filter(Boolean)
      .join(", ");
    parts.push(`${l(CS.lastDiagnosis)}: ${diagText}, ${fmtDate(d.date)}${detail ? `, ${detail}` : ""}`);
  } else {
    parts.push(l(CS.noDiagnosis));
  }

  if (stats) {
    if (stats.milk != null) parts.push(`${l(CS.milk)} ${stats.milk}`);
    if (stats.rumination != null) parts.push(`${l(CS.rumination)} ${stats.rumination}`);
    if (stats.eating != null) parts.push(`${l(CS.eating)} ${stats.eating}`);
  }
  return parts.join(". ");
}