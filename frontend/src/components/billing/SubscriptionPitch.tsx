"use client";

import Link from "next/link";
import { IconCreditCard, IconHelp } from "@/components/icons";
import { SocialIconRow } from "@/components/social/SocialIconRow";
import {
  formatPlanPrice,
  getPricingPlan,
  nextPaidPlanId,
  PAID_PLAN_ORDER,
  planDisplayName,
  planMonitorLimit,
} from "@/lib/plan-catalog";
import { cn } from "@/lib/utils";

type Variant = "banner" | "compact" | "sidebar";

type Props = {
  planId: string;
  searchesLimit: number;
  searchesUsed?: number;
  isTrial?: boolean;
  variant?: Variant;
  className?: string;
  force?: boolean;
};

export function SubscriptionPitch({
  planId,
  searchesLimit,
  searchesUsed = 0,
  isTrial = false,
  variant = "banner",
  className,
  force = false,
}: Props) {
  const isFree = planId === "free";
  const nextId = nextPaidPlanId(planId, searchesLimit);
  if (!force && !isFree && !nextId && planId === "pro" && variant === "banner") return null;

  const next = nextId ? getPricingPlan(nextId) : null;
  const remaining = Math.max(0, searchesLimit - searchesUsed);
  const nearLimit = remaining <= 2;

  if (variant === "sidebar") {
    return (
      <div className={cn("rounded-2xl border border-border bg-white p-4", className)}>
        <div className="text-[14px] font-semibold text-ink">
          {planDisplayName(planId)}
          {isTrial ? (
            <span className="ml-1 text-[12px] font-medium text-muted">· пробний «Старт»</span>
          ) : null}
        </div>
        <div className="mt-2 mb-2 flex justify-between text-[12px]">
          <span className="text-muted">Моніторинги</span>
          <span className="font-semibold text-ink">
            {searchesUsed}/{searchesLimit}
          </span>
        </div>
        <div className="h-1.5 overflow-hidden rounded-full bg-border">
          <div
            className={cn(
              "h-full rounded-full transition-all",
              nearLimit ? "bg-amber-500" : "bg-emerald",
            )}
            style={{
              width: `${searchesLimit > 0 ? Math.min(100, Math.round((searchesUsed / searchesLimit) * 100)) : 0}%`,
            }}
          />
        </div>
        {isTrial ? (
          <p className="mt-3 text-[12px] leading-snug text-muted">
            Після 7 днів — Free (1). Оплата від {formatPlanPrice("lite")} / 30 днів.
          </p>
        ) : isFree ? (
          <p className="mt-3 text-[12px] leading-snug text-muted">
            Старт — {formatPlanPrice("lite")} · до 10. Про — {formatPlanPrice("standard")} · до 30.
          </p>
        ) : next ? (
          <p className="mt-3 text-[12px] leading-snug text-muted">
            «{next.name}» — {formatPlanPrice(next.id)} / 30 днів · до {planMonitorLimit(next.id)}.
          </p>
        ) : null}
        <Link
          href="/app/billing"
          className={cn(
            "mt-3 flex w-full items-center justify-center rounded-xl px-3 py-2.5 text-[13px] font-semibold transition-colors",
            isFree || nearLimit
              ? "bg-emerald text-white hover:bg-emerald-dark"
              : "bg-ink text-white hover:bg-ink/90",
          )}
        >
          {isFree ? "Оформити підписку" : nearLimit ? "Збільшити ліміт" : "Тарифи та оплата"}
        </Link>
        <Link
          href="/app/support"
          className="mt-2 flex w-full items-center justify-center gap-1.5 rounded-xl border border-border bg-white px-3 py-2 text-[12px] font-medium text-ink transition-colors hover:bg-surface"
        >
          <IconHelp size={14} />
          Підтримка
        </Link>
        <SocialIconRow className="mt-3 border-t border-border/60 pt-3" />
      </div>
    );
  }

  if (variant === "compact") {
    return (
      <Link
        href="/app/billing"
        className={cn(
          "inline-flex w-full items-center justify-center gap-2 rounded-xl border border-border bg-white px-4 py-2.5 text-[13px] font-semibold text-ink transition-colors hover:bg-surface",
          className,
        )}
      >
        <IconCreditCard size={14} />
        {isFree ? "Оформити підписку" : nearLimit ? "Збільшити ліміт" : "Підписка"}
      </Link>
    );
  }

  return (
    <section
      className={cn(
        "rounded-2xl border border-border bg-white px-5 py-5 sm:px-6",
        className,
      )}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 max-w-xl">
          <p className="text-[12px] font-medium text-muted">
            {isFree || isTrial ? "Без підписки" : `Тариф «${planDisplayName(planId)}»`}
          </p>
          <h2 className="mt-1.5 text-[18px] font-semibold tracking-tight text-ink sm:text-[20px]">
            {isTrial
              ? "Пробний «Старт» — більше моніторингів після оплати"
              : isFree
                ? "Підключіть підписку, щоб не пропускати лоти"
                : next
                  ? "Більше моніторингів"
                  : "Підписка активна"}
          </h2>
          <p className="mt-2 text-[13px] leading-relaxed text-muted">
            {isTrial
              ? `Зараз до ${searchesLimit} пошуків. Після 7 днів — Free (1). «${next?.name ?? "Старт"}» — до ${planMonitorLimit(next?.id ?? "lite")}.`
              : isFree
                ? "Моніторинг AUTO.RIA і OLX, сповіщення в Telegram."
                : next
                  ? `Зараз ${searchesLimit} пошуків. «${next.name}» — до ${planMonitorLimit(next.id)}, від ${formatPlanPrice(next.id)}.`
                  : "До 100 моніторингів і пріоритетна обробка."}
          </p>
        </div>
        <Link
          href="/app/billing"
          className="inline-flex shrink-0 items-center gap-2 rounded-xl bg-emerald px-5 py-3 text-[14px] font-semibold text-white transition hover:bg-emerald-dark"
        >
          <IconCreditCard size={16} />
          {isFree ? "Оформити підписку" : next ? `На «${next.name}»` : "Керувати"}
        </Link>
      </div>

      <div className="mt-5 grid gap-2 sm:grid-cols-3">
        {PAID_PLAN_ORDER.map(id => {
          const p = getPricingPlan(id);
          if (!p) return null;
          const current = id === planId;
          const highlight = id === (next?.id ?? "standard");
          return (
            <Link
              key={id}
              href="/app/billing"
              className={cn(
                "rounded-xl border px-3 py-3 transition",
                highlight
                  ? "border-emerald/40 bg-emerald/10"
                  : "border-border bg-surface/40 hover:bg-surface",
              )}
            >
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-[13px] font-semibold text-ink">{p.name}</span>
                {current && <span className="text-[11px] font-medium text-emerald-dark">ваш</span>}
              </div>
              <div className="mt-1 text-[15px] font-semibold text-ink">
                {formatPlanPrice(id)}
                <span className="ml-1 text-[11px] font-medium text-muted">/ 30 дн.</span>
              </div>
              <div className="mt-1 text-[12px] text-muted">до {planMonitorLimit(id)} моніторингів</div>
            </Link>
          );
        })}
      </div>
    </section>
  );
}
