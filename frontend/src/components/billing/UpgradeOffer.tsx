"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ApiError, billing as billingApi } from "@/lib/api";
import { submitLiqPayCheckout } from "@/lib/liqpay-checkout";
import { Alert } from "@/components/ui/Alert";
import { cn } from "@/lib/utils";
import type { UpgradeQuote } from "@/types/api";

type Props = {
  open?: boolean;
  /** @deprecated залишено для сумісності. */
  compact?: boolean;
  className?: string;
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
  title = "Ліміт моніторингів вичерпано",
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

  return (
    <div className={cn("space-y-2", className)}>
      <div
        role="alert"
        className="rounded-2xl border border-amber-200 bg-amber-50 px-4 py-4 sm:px-5"
      >
        <h3 className="text-[15px] font-semibold leading-snug text-amber-950">{title}</h3>

        <div className="mt-2.5 space-y-2 text-[13px] leading-relaxed text-amber-950/80">
          {fetching && <p>Рахуємо доплату…</p>}

          {quote && !fetching && (
            <>
              <p>
                «{quote.target_plan_name}» — до {quote.target_searches_limit} моніторингів,{" "}
                {formatUah(quote.target_price_uah)} / {quote.target_period_days} днів.
              </p>

              {quote.credit_uah > 0 ? (
                <p>
                  Залишок «{quote.current_plan_name}»: {quote.days_remaining} дн. ≈{" "}
                  {formatUah(quote.credit_uah)}. До сплати зараз:{" "}
                  <span className="font-semibold text-amber-950">
                    {formatUah(quote.amount_due_uah)}
                  </span>
                  {!quote.enable_subscribe && <> · далі — повна ціна</>}
                </p>
              ) : quote.is_free_upgrade ? (
                <p className="font-medium text-amber-950">
                  Залишок покриває апгрейд — без доплати.
                </p>
              ) : (
                <p>
                  До сплати:{" "}
                  <span className="font-semibold text-amber-950">
                    {formatUah(quote.amount_due_uah)}
                  </span>
                </p>
              )}

              <p>
                <Link
                  href="/app/billing"
                  className="font-medium text-amber-950 underline-offset-2 hover:underline"
                >
                  Усі тарифи
                </Link>
              </p>
            </>
          )}
        </div>

        <button
          type="button"
          disabled={loading || fetching || !quote}
          onClick={() => void startCheckout()}
          className={cn(
            "mt-4 inline-flex w-full items-center justify-center rounded-xl bg-amber-600 px-4 py-3 text-[14px] font-semibold text-white transition-colors hover:bg-amber-700",
            "disabled:cursor-not-allowed disabled:opacity-60",
          )}
        >
          {loading
            ? "Відкриваємо оплату…"
            : quote?.is_free_upgrade
              ? "Активувати апгрейд"
              : quote
                ? `Оформити · ${formatUah(quote.amount_due_uah)}`
                : "Оформити підписку"}
        </button>
      </div>

      {error && (
        <Alert variant="danger" role="alert" title="Не вдалося відкрити оплату">
          {error}
        </Alert>
      )}
    </div>
  );
}
