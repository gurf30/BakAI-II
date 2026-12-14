import { getFarmId } from "@/lib/farm";
import { authHeaders } from "@/lib/bakaiLogin";

export async function fetchVetCowSummary(cowNumber) {
  const farmId = getFarmId();
  const cow = encodeURIComponent(String(cowNumber || "").trim());
  const res = await fetch(`/api/farms/${encodeURIComponent(farmId)}/treatments/cow-summary/${cow}`, {
    credentials: "same-origin",
    headers: authHeaders(),
  });
  if (!res.ok) {
    throw new Error(`cow-summary failed (${res.status})`);
  }
  return res.json();
}
