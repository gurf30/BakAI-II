import { useEffect, useState } from "react";
import { fetchVetCowSummary } from "@/lib/vetCowData";

// Loads the vet-app summary of one cow while its popup is open.
// status: "loading" | "ready" | "error"
export default function useVetCowSummary(cowNumber, open) {
  const [state, setState] = useState({ status: "loading", data: null });

  useEffect(() => {
    if (!open || !cowNumber) return undefined;
    let alive = true;
    setState({ status: "loading", data: null });
    fetchVetCowSummary(cowNumber)
      .then((data) => alive && setState({ status: "ready", data }))
      .catch(() => alive && setState({ status: "error", data: null }));
    return () => {
      alive = false;
    };
  }, [open, cowNumber]);

  return state;
}