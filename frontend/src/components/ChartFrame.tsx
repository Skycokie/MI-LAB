"use client";

import { Maximize2, Minimize2 } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useState,
  type ReactNode,
} from "react";

type Props = {
  children: ReactNode;
  /** Height when not fullscreen (Tailwind class). */
  heightClass?: string;
  className?: string;
  label?: string;
};

function nudgeResize() {
  requestAnimationFrame(() => {
    window.dispatchEvent(new Event("resize"));
  });
}

/** Shell with maximize → CSS fullscreen overlay (Escape to exit). */
export default function ChartFrame({
  children,
  heightClass = "h-[480px]",
  className = "",
  label = "Chart",
}: Props) {
  const [open, setOpen] = useState(false);
  const titleId = useId();

  const toggle = useCallback(() => {
    setOpen((v) => !v);
  }, []);

  useEffect(() => {
    if (!open) {
      nudgeResize();
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    nudgeResize();
    return () => {
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
      nudgeResize();
    };
  }, [open]);

  const btn = (
    <button
      type="button"
      onClick={toggle}
      title={open ? "Ieși din fullscreen (Esc)" : "Fullscreen"}
      aria-label={open ? `Minimizează ${label}` : `Fullscreen ${label}`}
      aria-pressed={open}
      className="rounded border border-zinc-700/80 bg-zinc-950/85 p-1.5 text-zinc-300 shadow-sm backdrop-blur-sm transition hover:border-zinc-500 hover:bg-zinc-900 hover:text-zinc-50"
    >
      {open ? (
        <Minimize2 className="h-3.5 w-3.5" strokeWidth={2} />
      ) : (
        <Maximize2 className="h-3.5 w-3.5" strokeWidth={2} />
      )}
    </button>
  );

  if (open) {
    return (
      <div
        className="fixed inset-0 z-[200] flex flex-col bg-zinc-950 p-3 sm:p-4"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
      >
        <div className="mb-2 flex shrink-0 items-center justify-between gap-3">
          <p id={titleId} className="truncate text-sm font-medium text-zinc-200">
            {label}
          </p>
          {btn}
        </div>
        <div className={`min-h-0 flex-1 ${className}`}>{children}</div>
      </div>
    );
  }

  return (
    <div className={`relative ${heightClass} ${className}`}>
      <div className="absolute right-2 top-2 z-10">{btn}</div>
      <div className="h-full w-full">{children}</div>
    </div>
  );
}
