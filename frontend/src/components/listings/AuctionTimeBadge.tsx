import { cn } from "@/lib/utils";
import { formatAuctionWhen } from "@/lib/auction-labels";

type Props = {
  datetime: string | null | undefined;
  className?: string;
  short?: boolean;
};

/** Компактний час торгів на фото. */
export function AuctionTimeBadge({ datetime, className, short = false }: Props) {
  const label = formatAuctionWhen(datetime, { short });
  if (!label) return null;

  return (
    <span
      className={cn(
        "inline-flex items-center rounded-md bg-ink/70 px-2 py-0.5 text-[10px] font-medium tabular-nums tracking-wide text-white backdrop-blur-sm",
        className,
      )}
    >
      {label}
    </span>
  );
}
