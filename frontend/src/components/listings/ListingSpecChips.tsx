import type { ComponentType, SVGProps } from "react";
import {
  IconAlert,
  IconCalendar,
  IconCar,
  IconEngine,
  IconFuel,
  IconGauge,
  IconGear,
  IconLocation,
} from "@/components/icons";
import { formatAuctionDamage, formatAuctionSaleStatus } from "@/lib/auction-labels";
import { resolveAuctionMiles } from "@/lib/auction-listing";
import {
  formatEngineVolume,
  resolveListingEngineVolume,
  resolveListingMileage,
} from "@/lib/listing-specs";
import { isAuctionListing, listingSellerLabel } from "@/lib/listing-seller";
import { cn, formatMileage } from "@/lib/utils";
import type { Listing } from "@/types/api";

type IconComp = ComponentType<SVGProps<SVGSVGElement> & { size?: number }>;

type Chip = {
  key: string;
  label: string;
  Icon: IconComp;
  muted?: boolean;
};

type Props = {
  listing: Listing;
  className?: string;
  chipClassName?: string;
  /** Показати локацію та продавця в чіпах (модалка). */
  showLocation?: boolean;
  showSeller?: boolean;
  /** Додаткові підсвітки AUTO.RIA тощо. */
  extras?: string[];
};

export function ListingSpecChip({
  Icon,
  children,
  className,
  muted = false,
}: {
  Icon: IconComp;
  children: React.ReactNode;
  className?: string;
  muted?: boolean;
}) {
  return (
    <span
      className={cn(
        "inline-flex max-w-full items-center gap-1 rounded-md bg-surface px-2 py-0.5 text-[11px] font-medium",
        muted ? "text-ink/70" : "text-ink/90",
        className,
      )}
    >
      <Icon size={12} className="shrink-0 text-muted" aria-hidden />
      <span className="truncate">{children}</span>
    </span>
  );
}

export function buildListingSpecChips(
  listing: Listing,
  opts?: { showLocation?: boolean; showSeller?: boolean; extras?: string[] },
): Chip[] {
  const auction = isAuctionListing(listing);
  const miles = auction ? resolveAuctionMiles(listing) : null;
  const mileageKm = resolveListingMileage(listing);
  const engineVolume = resolveListingEngineVolume(listing);
  const fuel =
    typeof listing.fuel === "string" ? listing.fuel.split(",")[0]?.trim() : "";
  const region =
    typeof listing.region === "string" ? listing.region.split(",")[0]?.trim() : "";
  const damage =
    auction &&
    listing.source_data &&
    typeof listing.source_data === "object" &&
    typeof (listing.source_data as { damage?: unknown }).damage === "string"
      ? formatAuctionDamage((listing.source_data as { damage?: string }).damage) ||
        String((listing.source_data as { damage?: string }).damage || "").trim()
      : "";

  const chips: Chip[] = [];

  if (listing.year > 0) {
    chips.push({ key: "year", label: String(listing.year), Icon: IconCalendar });
  }
  if (miles != null) {
    chips.push({
      key: "miles",
      label: `${miles.toLocaleString("uk-UA")} mi`,
      Icon: IconGauge,
    });
  } else if (mileageKm != null && mileageKm > 0) {
    chips.push({
      key: "mileage",
      label: formatMileage(mileageKm),
      Icon: IconGauge,
    });
  }
  if (engineVolume != null) {
    chips.push({
      key: "engine",
      label: formatEngineVolume(engineVolume),
      Icon: IconEngine,
    });
  }
  if (listing.transmission) {
    chips.push({
      key: "trans",
      label: listing.transmission,
      Icon: IconGear,
    });
  }
  if (fuel) {
    chips.push({ key: "fuel", label: fuel, Icon: IconFuel });
  }
  if (damage) {
    chips.push({ key: "damage", label: damage, Icon: IconAlert, muted: true });
  }
  if (auction) {
    const sale = formatAuctionSaleStatus(
      (listing.source_data as { sale_status?: unknown } | null)?.sale_status,
    );
    if (sale) {
      chips.push({ key: "sale", label: sale, Icon: IconCar, muted: true });
    }
  }
  if (opts?.showLocation && region) {
    chips.push({ key: "region", label: region, Icon: IconLocation });
  }
  if (opts?.showSeller) {
    chips.push({
      key: "seller",
      label: listingSellerLabel(listing),
      Icon: IconCar,
    });
  }
  for (const [index, item] of (opts?.extras || []).entries()) {
    if (!item) continue;
    chips.push({
      key: `extra-${index}`,
      label: item,
      Icon: IconCar,
      muted: true,
    });
  }

  return chips;
}

export function ListingSpecChips({
  listing,
  className,
  chipClassName,
  showLocation = false,
  showSeller = false,
  extras,
}: Props) {
  const chips = buildListingSpecChips(listing, {
    showLocation,
    showSeller,
    extras,
  });
  if (!chips.length) return null;

  return (
    <div className={cn("flex flex-wrap gap-1.5", className)}>
      {chips.map(chip => (
        <ListingSpecChip
          key={chip.key}
          Icon={chip.Icon}
          muted={chip.muted}
          className={chipClassName}
        >
          {chip.label}
        </ListingSpecChip>
      ))}
    </div>
  );
}
