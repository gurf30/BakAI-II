import React from "react";

// A tilted glass pouring milk — the mark of a milk-discard day.
export default function MilkPourGlyph({ color = "#7c2d12", size = 11 }) {
  return (
    <span className="inline-flex shrink-0" aria-hidden="true">
      <svg
        width={size}
        height={size}
        viewBox="0 0 24 24"
        fill="none"
        stroke={color}
        strokeWidth="2.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        {/* the glass, tipped to pour */}
        <g transform="rotate(-30 15 8)">
          <path d="M11 4h8l-1.2 9h-5.6Z" />
          <path d="M11.6 8.4h6.8" />
        </g>
        {/* the milk running out */}
        <path d="M6.6 12.4c-1.3 1.7-1.9 2.7-1.9 3.5a1.9 1.9 0 0 0 3.8 0c0-.8-.6-1.8-1.9-3.5Z" />
      </svg>
    </span>
  );
}