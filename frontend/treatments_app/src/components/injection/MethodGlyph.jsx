import React from "react";
import { Droplet, FlaskConical, Pill, SprayCan, Syringe } from "lucide-react";
import MilkPourGlyph from "@/components/injection/MilkPourGlyph";

// A small glyph for how the treatment is given — injection, drench, spray, …
const RULES = [
  [/שפיכ/, MilkPourGlyph],
  [/ספריי|ריסוס/, SprayCan],
  [/הגמעה|בקבוק|עירוי/, FlaskConical],
  [/אובלט|קפסול|נר/, Pill],
  [/מקומי|משחה/, Droplet],
];

export default function MethodGlyph({ type, color = "#ffffff", size = 11 }) {
  const name = String(type || "");
  const hit = RULES.find(([re]) => re.test(name));
  const Icon = hit ? hit[1] : Syringe;
  return (
    <span className="inline-flex shrink-0" title={name} aria-hidden="true">
      <Icon size={size} strokeWidth={2.5} color={color} />
    </span>
  );
}