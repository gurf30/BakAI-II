import React, { useEffect, useState } from "react";
import { Square, Volume2 } from "lucide-react";
import { CS } from "@/lib/cowSummaryTranslations";
import { useLang } from "@/lib/LanguageContext";

const VOICE_LANG = { he: "he-IL", en: "en-US", th: "th-TH", ml: "ml-IN" };

// Reads the given text aloud in the selected language (browser speech).
export default function SpeakButton({ text }) {
  const { lang } = useLang();
  const [speaking, setSpeaking] = useState(false);
  const synth = typeof window !== "undefined" ? window.speechSynthesis : null;

  useEffect(() => () => synth?.cancel(), [synth]);

  if (!synth) return null;

  const toggle = () => {
    if (speaking) {
      synth.cancel();
      setSpeaking(false);
      return;
    }
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = VOICE_LANG[lang] || "he-IL";
    utterance.onend = () => setSpeaking(false);
    utterance.onerror = () => setSpeaking(false);
    setSpeaking(true);
    synth.speak(utterance);
  };

  const label = speaking ? CS.stopReading : CS.readAloud;
  return (
    <button
      type="button"
      onClick={toggle}
      disabled={!text}
      aria-label={label[lang] || label.he}
      className="shrink-0 rounded-full border-2 flex items-center justify-center transition active:scale-95 disabled:opacity-40"
      style={{
        width: 40,
        height: 40,
        borderColor: "#1B365D",
        color: speaking ? "#ffffff" : "#1B365D",
        backgroundColor: speaking ? "#1B365D" : "#ffffff",
      }}
    >
      {speaking ? <Square className="w-4 h-4" fill="currentColor" /> : <Volume2 className="w-5 h-5" strokeWidth={2.5} />}
    </button>
  );
}