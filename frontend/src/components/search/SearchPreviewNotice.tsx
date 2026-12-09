"use client";

import { useState } from "react";
import { IconTelegram } from "@/components/icons";
import { TelegramConnectPrompt } from "@/components/search/TelegramConnectPrompt";
import { cn } from "@/lib/utils";
import type { SearchFreshness } from "@/lib/search-preview";

type Props = {
  total: number;
  shown: number;
  freshness: SearchFreshness;
  onSave: () => void;
  saving?: boolean;
  telegramConnected?: boolean;
  className?: string;
};

export function SearchPreviewNotice({
  total,
  shown,
  freshness,
  onSave,
  saving,
  telegramConnected,
  className,
}: Props) {
  const remaining = Math.max(total - shown, 0);
  const [showTgPrompt, setShowTgPrompt] = useState(false);

  const handleSaveClick = () => {
    if (saving) return;
    if (!telegramConnected) {
      setShowTgPrompt(true);
      return;
    }
    onSave();
  };

  return (
    <div
      className={cn(
        "mt-5 rounded-2xl border border-border bg-white p-4 sm:p-5",
        className,
      )}
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0">
          {remaining > 0 ? (
            <p className="text-[14px] leading-relaxed text-muted">
              {freshness === "new" ? "Свіжі за тиждень" : "За вашими фільтрами"}
              {" · "}ще{" "}
              <strong className="font-semibold text-ink">
                {remaining.toLocaleString("uk-UA")}+
              </strong>{" "}
              у наступних рядах
            </p>
          ) : (
            <p className="text-[14px] leading-relaxed text-muted">
              {freshness === "new"
                ? "Усі свіжі за тиждень уже на екрані"
                : "Усі знайдені авто вже на екрані"}
            </p>
          )}
        </div>

        <button
          type="button"
          onClick={handleSaveClick}
          disabled={saving}
          className={cn(
            "inline-flex w-full shrink-0 items-center justify-center gap-2 rounded-xl bg-[#229ED9] px-5 py-3 text-[14px] font-semibold text-white transition-colors hover:bg-[#1a8bc4] sm:w-auto",
            "disabled:cursor-not-allowed disabled:opacity-60",
          )}
        >
          <IconTelegram size={18} />
          {saving ? "Зберігаємо…" : "Зберегти пошук"}
        </button>
      </div>

      <TelegramConnectPrompt
        open={showTgPrompt}
        onClose={() => setShowTgPrompt(false)}
        onContinueWithoutTelegram={onSave}
        onConnected={onSave}
      />
    </div>
  );
}
