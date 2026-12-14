import React, { useRef } from "react";

// Six single-digit boxes shared by both gate screens. Controlled through one
// string so the parent decides when a code is complete.
export default function CodeBoxes({
  value = "",
  onChange,
  length = 6,
  disabled = false,
  ariaLabel = "",
}) {
  const refs = useRef([]);
  const digits = Array.from({ length }, (_, i) => value[i] || "");

  const setDigit = (index, raw) => {
    const digit = String(raw || "").replace(/\D/g, "").slice(-1);
    const next = [...digits];
    next[index] = digit;
    onChange?.(next.join(""));
    if (digit && index < length - 1) refs.current[index + 1]?.focus();
  };

  const handleKeyDown = (index, event) => {
    if (event.key === "Backspace" && !digits[index] && index > 0) {
      refs.current[index - 1]?.focus();
    }
  };

  const handlePaste = (event) => {
    event.preventDefault();
    const pasted = event.clipboardData.getData("text").replace(/\D/g, "").slice(0, length);
    if (!pasted) return;
    onChange?.(pasted.padEnd(length, "").slice(0, length).trimEnd());
    const nextEmpty = pasted.length < length ? pasted.length : length - 1;
    refs.current[nextEmpty]?.focus();
  };

  return (
    <div className="flex gap-2" dir="ltr">
      {digits.map((digit, index) => (
        <input
          key={index}
          ref={(el) => {
            refs.current[index] = el;
          }}
          type="text"
          inputMode="numeric"
          autoComplete="one-time-code"
          maxLength={1}
          value={digit}
          disabled={disabled}
          onChange={(e) => setDigit(index, e.target.value)}
          onKeyDown={(e) => handleKeyDown(index, e)}
          onPaste={handlePaste}
          aria-label={`${ariaLabel} ${index + 1}`}
          className="w-11 h-14 text-center text-2xl font-bold rounded-lg border-2 border-gray-200 focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/20 disabled:opacity-60"
          style={{
            color: "#1f2937",
            backgroundColor: "#ffffff",
            fontFamily: "var(--font-heading)",
          }}
        />
      ))}
    </div>
  );
}