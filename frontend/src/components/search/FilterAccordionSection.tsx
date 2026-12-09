"use client";

import { ChevronDown } from "lucide-react";
import { useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";

type Props = {
  title: string;
  defaultOpen?: boolean;
  badge?: number;
  children: ReactNode;
};

export function FilterAccordionSection({ title, defaultOpen = true, badge, children }: Props) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <section
      className={cn(
        "rounded-2xl border px-3 py-2 transition-colors sm:px-3.5",
        open ? "border-border/70 bg-surface/30" : "border-border/45 bg-white hover:border-border/70",
      )}
    >
      <button
        type="button"
        onClick={() => setOpen(v => !v)}
        className="flex w-full items-center justify-between gap-2 py-1.5 text-left"
      >
        <span className="flex items-center gap-2 text-[13px] font-semibold tracking-[-0.01em] text-ink sm:text-[14px]">
          {title}
          {badge != null && badge > 0 ? (
            <span className="rounded-full bg-emerald/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-dark">
              {badge}
            </span>
          ) : null}
        </span>
        <ChevronDown
          className={cn(
            "h-4 w-4 shrink-0 text-muted transition-transform duration-200",
            open && "rotate-180",
          )}
        />
      </button>
      {open ? <div className="mt-3 space-y-3.5 pb-1">{children}</div> : null}
    </section>
  );
}
