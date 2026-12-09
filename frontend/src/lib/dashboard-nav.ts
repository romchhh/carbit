import {
  IconSearch,
  IconHeart,
  IconBell,
  IconCreditCard,
  IconUser,
  IconCar,
  IconGavel,
  IconGlobe,
  IconCompare,
  IconShield,
} from "@/components/icons";
import { APP_AUCTIONS_HREF } from "@/lib/auction-entry";

export type NavBadgeKey = "notifications" | "monitors";

export type DashboardNavItem = {
  href: string;
  icon: typeof IconSearch;
  label: string;
  shortLabel?: string;
  badgeKey?: NavBadgeKey;
  badgeAccent?: boolean;
  tourId?: string;
};

export const primaryNav: DashboardNavItem[] = [
  { href: "/app/dashboard", icon: IconSearch, label: "Пошук", shortLabel: "Пошук", tourId: "nav-dashboard" },
  {
    href: APP_AUCTIONS_HREF,
    icon: IconGavel,
    label: "Аукціони",
    shortLabel: "Аукціони",
    tourId: "nav-auctions",
  },
  {
    href: "/app/monitors",
    icon: IconCar,
    label: "Мої моніторинги",
    shortLabel: "Монітори",
    badgeKey: "monitors",
    badgeAccent: true,
    tourId: "nav-monitors",
  },
  {
    href: "/app/vin",
    icon: IconShield,
    label: "Перевірка VIN",
    shortLabel: "VIN",
    tourId: "nav-vin",
  },
  { href: "/app/favorites", icon: IconHeart, label: "Обране", shortLabel: "Обране", tourId: "nav-favorites" },
  { href: "/app/notifications", icon: IconBell, label: "Сповіщення", shortLabel: "Алерти", badgeKey: "notifications", badgeAccent: true, tourId: "nav-notifications" },
];

export const secondaryNav: DashboardNavItem[] = [
  { href: "/app/account", icon: IconUser, label: "Акаунт", tourId: "nav-account" },
  { href: "/app/billing", icon: IconCreditCard, label: "Підписка", tourId: "nav-billing" },
  { href: "/app/compare", icon: IconCompare, label: "Порівняння", tourId: "nav-compare" },
  { href: "/app/suggest-source", icon: IconGlobe, label: "Запропонувати джерело", tourId: "nav-suggest-source" },
];

/** Bottom bar: акаунт — у шапці (аватар). Аукціони — у десктоп-меню. */
export const mobileNav: DashboardNavItem[] = [
  primaryNav[0], // Пошук
  primaryNav[2], // Моніторинги
  primaryNav[3], // VIN
  primaryNav[4], // Обране
  primaryNav[5], // Сповіщення
];
