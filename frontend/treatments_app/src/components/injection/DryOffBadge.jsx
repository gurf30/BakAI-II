import React, { useEffect, useState } from "react";
import { isDryOffDrug, loadDrugCourseInfo } from "@/lib/courseSpan";

// Shown only when a dry-off (יבוש) record is opened directly, e.g. in history.
// Dry-off is given once, so it carries no daily-injection status.
export default function DryOffBadge({ drug }) {
  const [catalog, setCatalog] = useState(null);

  useEffect(() => {
    let alive = true;
    loadDrugCourseInfo().then((c) => {
      if (alive) setCatalog(c);
    });
    return () => {
      alive = false;
    };
  }, []);

  if (!catalog || !isDryOffDrug(drug, catalog)) return null;

  return (
    <span
      className="shrink-0 rounded-md px-1 py-0.5 text-[0.6875rem] font-bold leading-tight whitespace-nowrap"
      style={{ backgroundColor: "#e0e7ff", color: "#3730a3" }}
    >
      יבוש · מנה אחת
    </span>
  );
}