"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ApiError, billing as billingApi } from "@/lib/api";
import { submitLiqPayCheckout } from "@/lib/liqpay-checkout";
import { Alert } from "@/components/ui/Alert";
import { IconCreditCard } from "@/components/icons";
import { cn } from "@/lib/utils";
import type { UpgradeQuote } from "@/types/api";

type Props = {
  /** Показати блок одразу (ліміт / без підписки). */
  open?: boolean;
  /** @deprecated залишено для сумісності — блок завжди читабельний. */
  compact?: boolean;
  className?: string;
  /** Якщо не задано — бекенд обере рекомендований план. */
  planId?: string;
  title?: string;
  onDone?: () => void;
};

function formatUah(n: number) {
  return `${n.toLocaleString("uk-UA")} грн`;
}

export function UpgradeOffer({
  open = true,
  className,
  planId,
  title,
  onDone,
}: Props) {
  const router = useRouter();
  const [quote, setQuote] = useState<UpgradeQuote | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [fetching, setFetching] = useState(false);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setFetching(true);
    setError("");
    billingApi
      .upgradeQuote(planId)
      .then(q => {
        if (!cancelled) setQuote(q);
      })
      .catch(err => {
        if (!cancelled) {
          setQuote(null);
          setError(err instanceof ApiError ? err.message : "Не вдалося порахувати апгрейд");
        }
      })
      .finally(() => {
        if (!cancelled) setFetching(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, planId]);

  const startCheckout = useCallback(async () => {
    if (!quote) return;
    setLoading(true);
    setError("");
    try {
      const checkout = await billingApi.checkout(quote.target_plan, true);
      if (checkout.free_upgrade) {
        onDone?.();
        router.push("/app/billing/success");
        router.refresh();
        return;
      }
      submitLiqPayCheckout(checkout.checkout_url, checkout.data, checkout.signature);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Не вдалося відкрити оплату");
      setLoading(false);
    }
  }, [quote, onDone, router]);

  if (!open) return null;

  const heading =
    title ?? (quote ? `Перейдіть на «${quote.target_plan_name}»` : "Збільште ліміт моніторингів");

  return (
    <div className={cn("space-y-3", className)}>
      <div
        role="alert"
        className="overflow-hidden rounded-2xl border border-amber-300/80 bg-gradient-to-b from-amber-50 to-white shadow-[0_10px_28px_-18px_rgba(180,83,9,0.45)]"
      >
        <div className="border-b border-amber-200/70 bg-amber-100/60 px-4 py-3.5 sm:px-5">
          <p className="text-[11px] font-semibold uppercase tracking-[0.08em] text-amber-800/80">
            Ліміт досягнуто
          </p>
          <h3 className="mt-1 text-[16px] font-black leading-snug tracking-tight text-amber-950 sm:text-[17px]">
            {heading}
          </h3>
        </div>

        <div className="space-y-4 px-4 py-4 sm:px-5 sm:py-5">
          {fetching && (
            <p className="text-[14px] leading-relaxed text-amber-900/80">Рахуємо доплату…</p>
          )}

          {quote && !fetching && (
            <>
              <div className="space-y-2.5 text-[14px] leading-relaxed text-amber-950/85">
                <p>
                  До{" "}
                  <span className="font-bold text-amber-950">
                    {quote.target_searches_limit} активних моніторингів
                  </span>
                  {" · "}
                  тариф «{quote.target_plan_name}»{" "}
                  <span className="font-bold text-amber-950">
                    {formatUah(quote.target_price_uah)}
                  </span>
                  {" / "}
                  {quote.target_period_days} днів
                </p>

                {quote.credit_uah > 0 ? (
                  <p className="rounded-xl border border-amber-200/80 bg-amber-50/80 px-3.5 py-3 text-[13px] leading-relaxed">
                    Залишок «{quote.current_plan_name}»: {quote.days_remaining} дн. ≈{" "}
                    <span className="font-semibold text-amber-950">
                      {formatUah(quote.credit_uah)}
                    </span>{" "}
                    кредиту.
                    {!quote.enable_subscribe && (
                      <> Далі після цього періоду — повна ціна тарифу.</>
                    )}
                  </p>
                ) : quote.is_free_upgrade ? (
                  <p className="rounded-xl border border-emerald/25 bg-emerald/10 px-3.5 py-3 text-[13px] font-semibold text-emerald-dark">
                    Залишок повністю покриває апгрейд — без доплати.
                  </p>
                ) : null}
              </div>

              <div className="flex items-end justify-between gap-3 border-t border-amber-200/70 pt-3.5">
                <div>
                  <p className="text-[11px] font-semibold uppercase tracking-wide text-amber-800/70">
                    До сплати
                  </p>
                  <p className="mt-0.5 text-[22px] font-black tracking-tight text-amber-950 sm:text-[24px]">
                    {formatUah(quote.amount_due_uah)}
                  </p>
                </div>
                <Link
                  href="/app/billing"
                  className="mb-1 text-[13px] font-semibold text-amber-900 underline-offset-2 hover:underline"
                >
                  Усі тарифи
                </Link>
              </div>
            </>
          )}

          <button
            type="button"
            disabled={loading || fetching || !quote}
            onClick={() => void startCheckout()}
            className={cn(
              "inline-flex w-full items-center justify-center gap-2 rounded-2xl bg-amber-600 px-4 py-3.5 text-[15px] font-bold text-white shadow-[0_12px_24px_-14px_rgba(217,119,6,0.9)] transition-colors hover:bg-amber-700",
              "disabled:cursor-not-allowed disabled:opacity-60",
            )}
          >
            <IconCreditCard size={18} className="opacity-90" />
            {loading
              ? "Відкриваємо оплату…"
              : quote?.is_free_upgrade
                ? "Активувати апгрейд"
                : quote
                  ? `Оформити · ${formatUah(quote.amount_due_uah)}`
                  : "Оформити підписку"}
          </button>
        </div>
      </div>

      {error && (
        <Alert variant="danger" role="alert" title="Не вдалося відкрити оплату">
          {error}
        </Alert>
      )}
    </div>
  );
}
