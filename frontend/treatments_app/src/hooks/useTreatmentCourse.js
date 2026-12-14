import { useEffect, useState } from "react";
import { farmData } from "@/lib/farmData";

// Progress of one treatment course: how many injection days it holds and how
// many of them are already marked as done.
export default function useTreatmentCourse(task) {
  const [course, setCourse] = useState(null);
  const key = task
    ? [task.cow_number, task.drug, task.start_date || task.injection_date].join("|")
    : "";

  useEffect(() => {
    let alive = true;
    if (!task) return undefined;
    setCourse(null);
    farmData
      .filter(
        "InjectionTask",
        {
          cow_number: task.cow_number,
          drug: task.drug,
          start_date: task.start_date || task.injection_date,
        },
        undefined,
        100
      )
      .then((items) => {
        if (!alive) return;
        setCourse({ total: items.length, done: items.filter((t) => t.done).length });
      })
      .catch(() => {
        if (alive) setCourse({ total: 0, done: 0 });
      });
    return () => {
      alive = false;
    };
  }, [key]);

  return course;
}