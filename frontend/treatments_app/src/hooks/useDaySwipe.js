import { useRef, useState } from "react";

/**
 * Horizontal swipe on the day's list:
 * finger to the left → next day, finger to the right → previous day.
 * Vertical movement is left to the page scroll.
 */
export default function useDaySwipe({ onNext, onPrev, threshold = 60 }) {
  const start = useRef(null);
  const [offset, setOffset] = useState(0);

  const reset = () => {
    start.current = null;
    setOffset(0);
  };

  const onTouchStart = (e) => {
    if (e.touches.length !== 1) {
      start.current = null;
      return;
    }
    start.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  };

  const onTouchMove = (e) => {
    if (!start.current || e.touches.length !== 1) return;
    const dx = e.touches[0].clientX - start.current.x;
    const dy = e.touches[0].clientY - start.current.y;
    if (Math.abs(dy) > Math.abs(dx)) {
      setOffset(0);
      return;
    }
    setOffset(Math.max(-70, Math.min(70, dx * 0.5)));
  };

  const onTouchEnd = (e) => {
    if (!start.current) return;
    const touch = e.changedTouches && e.changedTouches[0];
    const from = start.current;
    reset();
    if (!touch) return;
    const dx = touch.clientX - from.x;
    const dy = touch.clientY - from.y;
    if (Math.abs(dx) < threshold) return;
    if (Math.abs(dx) < Math.abs(dy) * 1.4) return;
    if (dx < 0) onNext && onNext();
    else onPrev && onPrev();
  };

  return {
    offset,
    handlers: {
      onTouchStart,
      onTouchMove,
      onTouchEnd,
      onTouchCancel: reset,
    },
  };
}