import { farmData } from "@/lib/farmData";

// The herd's milking state, loaded once per screen: cow number → is_milking.
// A dry cow, a calf, a heifer or a fattening animal has no milk, so there is
// nothing to throw away and no warning to show.
export async function loadMilkingMap() {
  const rows = await farmData.list("AllowedCow", "-created_date", 5000);
  const map = {};
  for (const row of rows || []) {
    const cow = String(row.cow_number ?? "").trim();
    if (!cow) continue;
    if (row.is_milking === true) map[cow] = true;
    else if (row.is_milking === false && map[cow] !== true) map[cow] = false;
  }
  return map;
}

// undefined = not filled in yet → keep today's behaviour (show the mark)
export const milkingState = (map, cowNumber) =>
  (map || {})[String(cowNumber ?? "").trim()];