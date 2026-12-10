import { cn } from "@/lib/utils";
import {
  resolveListingPriceDrop,
  type ListingPriceDrop,
} from "@/lib/listing-price-drop";
import { PriceDropBadge } from "@/components/listings/PriceDropBadge";
import {
  convertPrice,
  currencySuffix,
  formatListingPrice,
  resolveDisplayCurrency,
  resolveListingCurrency,
  type DisplayCurrency,
} from "@/lib/display-currency";
import { isAuctionListing } from "@/lib/listing-seller";
import {
  resolveAuctionAcv,
  resolveAuctionLiveBid,
} from "@/lib/auction-listing";
import type { Listing } from "@/types/api";

type Props = {
  listing: Listing;
  displayCurrency: DisplayCurrency;
  className?: string;
  priceClassName?: string;
  previousClassName?: string;
  badgeClassName?: string;
  showBadge?: boolean;
};

function formatAuctionAmount(
  amount: number,
  listingCurrency: string | null | undefined,
  displayCurrency: DisplayCurrency,
): string {
  const from = resolveListingCurrency(listingCurrency);
  const to = resolveDisplayCurrency(displayCurrency);
  const value = convertPrice(amount, from, to);
  if (to === "USD") {
    return `$${Math.round(value).toLocaleString("en-US")}`;
  }
  return `${Math.round(value).toLocaleString("uk-UA")} ${currencySuffix(to)}`;
}

export function ListingPriceDisplay({
  listing,
  displayCurrency,
  className,
  priceClassName,
  previousClassName,
  badgeClassName,
  showBadge = true,
}: Props) {
  const price = Number(listing.price) || 0;
  const drop = resolveListingPriceDrop(listing);
  const auction = isAuctionListing(listing);
  const liveBid = auction ? resolveAuctionLiveBid(listing) : null;
  const acv = auction ? resolveAuctionAcv(listing) : null;
  const priceIsAcv = Boolean(
    listing.source_data &&
      typeof listing.source_data === "object" &&
      (listing.source_data as { price_is_acv?: unknown }).price_is_acv === true,
  );

  if (auction && !drop) {
    const showAsBid = Boolean(liveBid && liveBid > 0 && !priceIsAcv);
    const orientAmount =
      priceIsAcv && price > 0
        ? price
        : acv && acv > 0
          ? acv
          : price > 0
            ? price
            : null;
    const hasPrimaryMoney = showAsBid || orientAmount != null;
    const acvLabel =
      acv && acv > 0
        ? formatAuctionAmount(acv, listing.currency, displayCurrency)
        : "";
    const showAcv = Boolean(showAsBid && acvLabel && acv !== liveBid);
    const primaryLabel = hasPrimaryMoney
      ? formatAuctionAmount(
          showAsBid ? (liveBid as number) : (orientAmount as number),
          listing.currency,
          displayCurrency,
        )
      : "";

    return (
      <span className={cn("inline-flex flex-col gap-1", className)}>
        {showAsBid ? (
          <>
            <span className="text-[10px] font-medium leading-none text-muted">
              Актуальна ставка
            </span>
            <span
              className={cn(
                "font-semibold tabular-nums tracking-tight text-ink",
                priceClassName,
              )}
            >
              {primaryLabel}
            </span>
          </>
        ) : hasPrimaryMoney ? (
          <>
            <span className="text-[10px] font-medium leading-none text-muted">
              {priceIsAcv || acv ? "Орієнтовна кінцева ціна" : "Ціна лота"}
            </span>
            <span
              className={cn(
                "font-semibold tabular-nums tracking-tight text-ink",
                priceClassName,
              )}
            >
              {primaryLabel}
            </span>
          </>
        ) : (
          <>
            <span className="text-[10px] font-medium leading-none text-muted">
              Актуальна ставка
            </span>
            <span
              className={cn(
                "font-semibold tracking-tight text-ink",
                priceClassName,
                "text-[17px] sm:text-[18px]",
              )}
            >
              Ставки ще немає
            </span>
            <span className="text-[10px] leading-snug text-muted/80">
              У видачі ще $0: ставок немає, це не ціна продажу. Під час торгів з’явиться сума.
            </span>
          </>
        )}
        {showAcv ? (
          <span className="mt-0.5 text-[11px] leading-snug text-muted">
            <span className="font-medium text-ink/75">Орієнтовна кінцева (ACV):</span>{" "}
            <span className="tabular-nums">{acvLabel}</span>
            <span className="block text-[10px] text-muted/80">
              Не гарантія продажу — орієнтир страхової оцінки
            </span>
          </span>
        ) : showAsBid ? (
          <span className="text-[10px] leading-snug text-muted/80">
            Фінальна ціна на торгах може відрізнятися
          </span>
        ) : null}
      </span>
    );
  }

  const currentLabel = formatListingPrice(
    price,
    listing.currency,
    displayCurrency,
    listing.source_data,
  );

  if (!drop) {
    return (
      <span className={cn("inline-flex flex-col items-start gap-0.5", className)}>
        <span className={cn("font-black leading-none text-ink", priceClassName)}>
          {currentLabel}
        </span>
        {priceIsAcv ? (
          <span className="text-[11px] text-muted/70">орієнтовна ACV</span>
        ) : null}
      </span>
    );
  }

  const previousLabel = formatListingPrice(
    drop.previousPrice,
    drop.previousCurrency ?? listing.currency,
    displayCurrency,
    listing.source_data,
  );

  return (
    <div className={cn("flex flex-col items-start gap-1", className)}>
      <div className="flex flex-wrap items-center gap-2">
        <span className={cn("font-black leading-none text-ink", priceClassName)}>
          {currentLabel}
        </span>
        <span
          className={cn(
            "text-[13px] font-semibold leading-none text-muted line-through decoration-muted/70",
            previousClassName,
          )}
        >
          {previousLabel}
        </span>
      </div>
      {showBadge && (
        <PriceDropBadge dropPercent={drop.dropPercent} variant="label" className={badgeClassName} />
      )}
    </div>
  );
}

export function listingPriceDropBadge(listing: Listing): ListingPriceDrop | null {
  return resolveListingPriceDrop(listing);
}
