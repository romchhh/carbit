"use client";

import { useRouter } from "next/navigation";
import { IconCheck, IconTelegram } from "@/components/icons";
import { cn } from "@/lib/utils";

type Props = {
  connected: boolean;
  connectedMonitorId?: string | null;
  saving?: boolean;
  limitReached?: boolean;
  onSave: () => void;
  className?: string;
  compact?: boolean;
};

/** Кнопка підключення моніторингу. */
export function DesktopSearchMonitorFab({
  connected,
  connectedMonitorId,
  saving,
  limitReached,
  onSave,
  className,
  compact = false,
}: Props) {
  const router = useRouter();

  const handleClick = () => {
    if (saving || limitReached) return;
    if (connected && connectedMonitorId) {
      router.push(`/app/monitors/${connectedMonitorId}`);
      return;
    }
    onSave();
  };

  if (connected) {
    return (
      <button
        type="button"
        data-tour="save-search"
        onClick={handleClick}
        className={cn(
          "flex w-full items-center justify-center gap-2 rounded-2xl border border-emerald/40 bg-emerald/10 px-4 font-semibold text-emerald-dark transition-colors hover:bg-emerald/15",
          compact ? "py-2.5 text-[12px]" : "py-3 text-[14px]",
          className,
        )}
      >
        <IconCheck size={compact ? 16 : 18} strokeWidth={2.5} className="text-emerald" />
        Моніторинг підключено
      </button>
    );
  }

  return (
    <button
      type="button"
      data-tour="save-search"
      onClick={handleClick}
      disabled={saving || limitReached}
      className={cn(
        "flex w-full items-center justify-center gap-2 rounded-2xl bg-orange-500 px-4 font-semibold text-white transition-colors hover:bg-orange-600",
        "disabled:cursor-not-allowed disabled:opacity-65",
        compact ? "py-2.5 text-[12px]" : "py-3 text-[14px]",
        className,
      )}
    >
      <IconTelegram size={compact ? 16 : 18} className="text-white" />
      {saving ? "Підключаємо…" : "Підключити моніторинг"}
    </button>
  );
}
