export const APP_ICON_SRC = "/icons/app-icon.svg";
export const FULL_LOGO_SRC = "/icons/logo-carbit.png";
export const FULL_LOGO_WHITE_SRC = "/icons/logo-carbit-white.png";
export const PWA_ICON_192_SRC = "/icons/icon-192.png";
export const PWA_ICON_512_SRC = "/icons/icon-512.png";

export const SOURCE_LOGOS = {
  autoRia: "/icons/source-auto-ria.png",
  olx: "/icons/source-olx.png",
  telegram: "/icons/source-telegram.png",
  imperiya: "/icons/source-imperiya.png",
  udrive: "/icons/source-udrive.png",
  copart: "/icons/source-copart.png",
  iaai: "/icons/source-iaai.png",
} as const;

export const LANDING_IMAGES = {
  hero: "/icons/hero-home.png",
  howItWorksSetup: "/icons/how-it-works-setup.png",
  howItWorksScan: "/icons/how-it-works-scan.png",
  howItWorksNotify: "/icons/how-it-works-notify.png",
} as const;

/** Горизонтальний логотип з brand kit (EPS → PNG у public/partners). */
export const BANK_PARTNER_BIZBANK = {
  src: "/partners/bizbank-horizontal.png",
  logoWhiteSrc: "/partners/bizbank-white.svg",
  href: "https://www.bisbank.com.ua/",
  /** Сторінка продукту «Готівка на автівку» — кнопка «Умови банку». */
  creditHref: "https://www.bisbank.com.ua/credits/kredyt-hotivka-na-avtivku/",
  alt: "БІЗБАНК — банк-партнер",
} as const;
