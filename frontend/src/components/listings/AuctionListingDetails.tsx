import { cn } from "@/lib/utils";
import {
  auctionListingSpecGroups,
  type AuctionSpecGroup,
} from "@/lib/auction-listing";
import type { Listing } from "@/types/api";

type Props = {
  listing: Listing;
  className?: string;
  /** Без полів, які вже є в шапці/чіпах. */
  compact?: boolean;
};

function SpecRows({ rows }: { rows: AuctionSpecGroup["rows"] }) {
  return (
    <dl className="divide-y divide-border/60">
      {rows.map(row => {
        const mono = row.label === "VIN" || row.label === "Лот";
        return (
          <div
            key={row.label}
            className="flex items-start justify-between gap-4 py-2.5 first:pt-0 last:pb-0"
          >
            <dt className="shrink-0 pt-0.5 text-[12px] text-muted">{row.label}</dt>
            <dd className="min-w-0 text-right">
              <span
                className={cn(
                  "block text-[13px] font-medium leading-snug text-ink break-words",
                  mono && "font-mono text-[12px] tracking-wide",
                )}
              >
                {row.value}
              </span>
              {row.hint ? (
                <span className="mt-0.5 block text-[11px] font-normal leading-snug text-muted">
                  {row.hint}
                </span>
              ) : null}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

/** Чистий список характеристик аукціону замість сітки карток. */
export function AuctionListingDetails({ listing, className, compact = false }: Props) {
  const groups = auctionListingSpecGroups(listing, { compact });
  if (!groups.length) return null;

  return (
    <div className={cn("space-y-5", className)}>
      {groups.map(group => (
        <section key={group.title}>
          <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-[0.06em] text-muted">
            {group.title}
          </h3>
          <div className="rounded-xl border border-border/70 bg-surface/40 px-3.5 py-1">
            <SpecRows rows={group.rows} />
          </div>
        </section>
      ))}
    </div>
  );
}
