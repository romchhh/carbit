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
    const primaryAmount = liveBid && liveBid > 0 ? liveBid : price;
    const primaryLabel = formatAuctionAmount(
      primaryAmount,
      listing.currency,
      displayCurrency,
    );
    const showAsBid = Boolean(liveBid && liveBid > 0 && !priceIsAcv);
    const acvLabel =
      acv && acv > 0 && (!showAsBid || acv !== liveBid)
        ? formatAuctionAmount(acv, listing.currency, displayCurrency)
        : "";

    return (
      <span className={cn("inline-flex flex-col items-start gap-1", className)}>
        <span className={cn("font-semibold tabular-nums tracking-tight text-ink", priceClassName)}>
          {primaryLabel}
        </span>
        {showAsBid && acvLabel ? (
          <span className="text-[11px] tabular-nums text-muted">
            ACV {acvLabel}
          </span>
        ) : priceIsAcv || (!showAsBid && acvLabel) ? (
          <span className="text-[11px] text-muted/70">орієнтовна ACV</span>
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
