"use client";

import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { SEARCH_HINTS, SEARCH_LABELS } from "@/lib/search-flavor";
import { cn } from "@/lib/utils";

export type SearchGatheringVariant = "market" | "auction";

type FlyerSeed = {
  brand: string;
  price: string;
  photo: string;
};

type ChaoticFlyer = FlyerSeed & {
  tx: string;
  ty: string;
  mx: string;
  my: string;
  ex: string;
  ey: string;
  rot: string;
  rotMid: string;
  rotEnd: string;
  delay: string;
  dur: string;
  z: number;
  wobble: "a" | "b";
};

const MARKET_SEEDS: FlyerSeed[] = [
  {
    brand: "Toyota",
    price: "18 400 $",
    photo: "https://images.unsplash.com/photo-1621007947382-bb3c3994e3fb?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "BMW",
    price: "24 900 $",
    photo: "https://images.unsplash.com/photo-1555215695-3004980ad54e?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "VW",
    price: "12 800 $",
    photo: "https://images.unsplash.com/photo-1552519507-da3b142c6e3d?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Skoda",
    price: "9 600 $",
    photo: "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Honda",
    price: "15 200 $",
    photo: "https://images.unsplash.com/photo-1606664515524-ed2f786a0bd6?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Audi",
    price: "31 500 $",
    photo: "https://images.unsplash.com/photo-1618843479313-40f8afb4b4d8?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Hyundai",
    price: "11 900 $",
    photo: "https://images.unsplash.com/photo-1549317661-bd32c8ce0db2?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Kia",
    price: "10 400 $",
    photo: "https://images.unsplash.com/photo-1617814076367-b759c7d7e738?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Mazda",
    price: "14 700 $",
    photo: "https://images.unsplash.com/photo-1617531653520-bd4f8c4d4a9a?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Ford",
    price: "13 100 $",
    photo: "https://images.unsplash.com/photo-1551830820-330a71b99659?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Nissan",
    price: "8 900 $",
    photo: "https://images.unsplash.com/photo-1619767886558-efdc259cde1a?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Mercedes",
    price: "27 300 $",
    photo: "https://images.unsplash.com/photo-1618843479313-40f8afb4b4d8?auto=format&fit=crop&w=400&q=65&h=240",
  },
];

const AUCTION_SEEDS: FlyerSeed[] = [
  {
    brand: "Copart",
    price: "4 200 $",
    photo: "https://images.unsplash.com/photo-1489824904134-891ab64532f1?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "IAAI",
    price: "6 800 $",
    photo: "https://images.unsplash.com/photo-1503376780353-7e6692767b70?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Camry",
    price: "ACV 12k",
    photo: "https://images.unsplash.com/photo-1621007947382-bb3c3994e3fb?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "F-150",
    price: "Bid 3.1k",
    photo: "https://images.unsplash.com/photo-1605893477799-b99e3b8b93bb?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Tesla",
    price: "7 900 $",
    photo: "https://images.unsplash.com/photo-1560958089-b8a1929cea89?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "BMW",
    price: "5 500 $",
    photo: "https://images.unsplash.com/photo-1555215695-3004980ad54e?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Lot",
    price: "#81234",
    photo: "https://images.unsplash.com/photo-1542362567-b07e54389848?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Mustang",
    price: "Live",
    photo: "https://images.unsplash.com/photo-1492144534655-ae79c964c9d7?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Civic",
    price: "3 900 $",
    photo: "https://images.unsplash.com/photo-1606664515524-ed2f786a0bd6?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Wrangler",
    price: "Ended",
    photo: "https://images.unsplash.com/photo-1533473359331-0135ef1b58bf?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Charger",
    price: "6 100 $",
    photo: "https://images.unsplash.com/photo-1542362567-b07e54389848?auto=format&fit=crop&w=400&q=70",
  },
  {
    brand: "Silverado",
    price: "8 400 $",
    photo: "https://images.unsplash.com/photo-1605893477799-b99e3b8b93bb?auto=format&fit=crop&w=400&q=70",
  },
];

const AUCTION_LABELS = [
  "Збираємо лоти з Copart і IAAI…",
  "Летять з майданчиків по всьому США…",
  "Злітаються найсвіжіші ставки…",
] as const;

const AUCTION_HINTS = [
  "Картки летять з різних аукціонів — скоро покажемо те, що підійшло під фільтри.",
  "Майже як у залі торгів: лоти з усіх боків збираються в одну стрічку.",
] as const;

/** Хаотичні траєкторії з усіх кутів і сторін — детерміновано, без random на кожен рендер. */
function buildChaoticFlyers(
  seeds: FlyerSeed[],
  salt: number,
  scale: number,
): ChaoticFlyer[] {
  return seeds.map((seed, i) => {
    const n = i + salt * 3;
    const angleStart = ((n * 53 + 11) % 360) * (Math.PI / 180);
    const angleMid = ((n * 97 + 29) % 360) * (Math.PI / 180);
    const dist = (235 + (n % 6) * 38 + (n % 4) * 22) * scale;
    const tx = Math.round(Math.cos(angleStart) * dist);
    const ty = Math.round(Math.sin(angleStart) * dist * 0.78);

    const midFactor = 0.28 + (n % 5) * 0.09;
    const mx = Math.round(Math.cos(angleMid) * dist * midFactor);
    const my = Math.round(Math.sin(angleMid) * dist * midFactor * 0.7);

    const ex = Math.round(((n * 19) % 11 - 5) * 13 + ((n + salt) % 4) * 5);
    const ey = Math.round(((n * 31) % 9 - 4) * 14 - (n % 3) * 5);

    return {
      ...seed,
      tx: `${tx}px`,
      ty: `${ty}px`,
      mx: `${mx}px`,
      my: `${my}px`,
      ex: `${ex}px`,
      ey: `${ey}px`,
      rot: `${-32 + (n % 17) * 4}deg`,
      rotMid: `${(n % 13 - 6) * 11}deg`,
      rotEnd: `${(n % 9 - 4) * 5}deg`,
      delay: `${(n * 149 + salt * 67) % 1200}ms`,
      dur: `${2.05 + (n % 7) * 0.26}s`,
      z: 1 + (n % 6),
      wobble: n % 2 === 0 ? "a" : "b",
    };
  });
}

function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(mq.matches);
    update();
    mq.addEventListener("change", update);
    return () => mq.removeEventListener("change", update);
  }, []);
  return reduced;
}

function useFakeProgress(active: boolean): number {
  const [progress, setProgress] = useState(0);
  const wasActive = useRef(false);

  useEffect(() => {
    if (active) {
      wasActive.current = true;
      setProgress(10);
      const id = window.setInterval(() => {
        setProgress(current => {
          if (current >= 92) return current;
          const increment = current < 30 ? 9 : current < 60 ? 5 : current < 85 ? 2 : 0.6;
          return Math.min(current + increment, 92);
        });
      }, 320);
      return () => window.clearInterval(id);
    }

    if (!wasActive.current) return;
    setProgress(100);
    const hide = window.setTimeout(() => {
      setProgress(0);
      wasActive.current = false;
    }, 400);
    return () => window.clearTimeout(hide);
  }, [active]);

  return progress;
}

function MiniFlyerCard({ flyer, auction }: { flyer: ChaoticFlyer; auction: boolean }) {
  return (
    <div
      className={cn(
        "search-gather-card pointer-events-none w-[9.25rem] overflow-hidden rounded-xl border border-white/85 bg-white shadow-[0_10px_28px_-10px_rgba(10,12,14,0.4)]",
        flyer.wobble === "b" && "search-gather-card--b",
      )}
      style={
        {
          "--gather-tx": flyer.tx,
          "--gather-ty": flyer.ty,
          "--gather-mx": flyer.mx,
          "--gather-my": flyer.my,
          "--gather-ex": flyer.ex,
          "--gather-ey": flyer.ey,
          "--gather-rot": flyer.rot,
          "--gather-rot-mid": flyer.rotMid,
          "--gather-rot-end": flyer.rotEnd,
          "--gather-delay": flyer.delay,
          "--gather-dur": flyer.dur,
          "--gather-z": flyer.z,
        } as CSSProperties
      }
      aria-hidden
    >
      <div className="relative h-[3.75rem] w-full overflow-hidden bg-surface">
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={flyer.photo}
          alt=""
          className="h-full w-full object-cover"
          loading="eager"
          decoding="async"
          draggable={false}
        />
        <div className="absolute inset-0 bg-gradient-to-t from-black/35 via-transparent to-transparent" />
        <div className="absolute bottom-1 left-1.5 rounded-md bg-black/55 px-1.5 py-0.5 text-[8px] font-bold uppercase tracking-wide text-white">
          {auction ? "USA" : "UA"}
        </div>
      </div>
      <div className="px-2 py-1.5">
        <p className="truncate text-[11px] font-semibold text-ink">{flyer.brand}</p>
        <p className="text-[9px] font-medium text-muted">{flyer.price}</p>
      </div>
    </div>
  );
}

type Props = {
  variant?: SearchGatheringVariant;
  mode?: "full" | "overlay" | "compact";
  className?: string;
};

export function SearchGatheringCards({
  variant = "market",
  mode = "full",
  className,
}: Props) {
  const reduced = useReducedMotion();
  const auction = variant === "auction";
  const scale = mode === "compact" ? 0.62 : mode === "overlay" ? 0.78 : 1;
  const flyers = useMemo(
    () => buildChaoticFlyers(auction ? AUCTION_SEEDS : MARKET_SEEDS, auction ? 1 : 0, scale),
    [auction, scale],
  );
  const [tick, setTick] = useState(0);
  const progress = useFakeProgress(true);

  useEffect(() => {
    if (reduced) return;
    const id = window.setInterval(() => setTick(t => t + 1), 3200);
    return () => window.clearInterval(id);
  }, [reduced]);

  const labelPool = auction ? AUCTION_LABELS : SEARCH_LABELS;
  const hintPool = auction ? AUCTION_HINTS : SEARCH_HINTS;
  const label = labelPool[tick % labelPool.length]!;
  const hint = hintPool[tick % hintPool.length]!;

  const heightClass =
    mode === "compact"
      ? "h-[200px]"
      : mode === "overlay"
        ? "h-full min-h-[220px]"
        : "h-[min(440px,52vh)]";

  if (reduced) {
    return (
      <div
        className={cn(
          "flex flex-col items-center justify-center gap-2 rounded-2xl border border-border/70 bg-white px-4",
          heightClass,
          className,
        )}
        role="status"
      >
        <p className="text-[13px] font-medium text-muted">Шукаємо авто…</p>
        <p className="text-[12px] tabular-nums text-muted">{Math.round(progress)}%</p>
      </div>
    );
  }

  return (
    <div
      className={cn(
        "search-gather-stage relative overflow-hidden rounded-2xl border",
        auction ? "border-ink/10 bg-[#F6F7F9]" : "border-emerald/15 bg-gradient-to-b from-emerald/[0.06] to-white",
        heightClass,
        mode === "overlay" && "border-0 bg-white/85 shadow-none backdrop-blur-[2px]",
        className,
      )}
      role="status"
      aria-live="polite"
      aria-label={label}
      aria-valuenow={Math.round(progress)}
      aria-valuemin={0}
      aria-valuemax={100}
    >
      <div
        className="search-gather-radar pointer-events-none absolute left-1/2 top-[42%] h-40 w-40 -translate-x-1/2 -translate-y-1/2 rounded-full"
        aria-hidden
      />
      <div
        className="search-gather-radar search-gather-radar-delay pointer-events-none absolute left-1/2 top-[42%] h-52 w-52 -translate-x-1/2 -translate-y-1/2 rounded-full"
        aria-hidden
      />
      <div
        className="search-gather-vortex pointer-events-none absolute left-1/2 top-[42%] z-[1] h-16 w-16 -translate-x-1/2 -translate-y-1/2 rounded-full"
        aria-hidden
      />

      {flyers.map((flyer, i) => (
        <MiniFlyerCard key={`${flyer.brand}-${i}`} flyer={flyer} auction={auction} />
      ))}

      <div
        className={cn(
          "pointer-events-none absolute inset-x-0 bottom-0 z-[3] px-4 pb-4 pt-10",
          "bg-gradient-to-t from-white via-white/95 to-transparent",
          mode === "overlay" && "from-white/95",
        )}
      >
        <div className="mb-2 flex items-end justify-between gap-3">
          <p className="min-w-0 flex-1 text-[13px] font-semibold tracking-[-0.01em] text-ink">
            {label}
          </p>
          <span className="shrink-0 text-[12px] font-semibold tabular-nums text-emerald-dark">
            {Math.round(progress)}%
          </span>
        </div>
        <p className="max-w-md text-[11px] leading-relaxed text-muted">{hint}</p>
        <div className="mt-3 h-1.5 overflow-hidden rounded-full bg-border/60">
          <div
            className="h-full rounded-full bg-gradient-to-r from-emerald to-emerald-dark transition-[width] duration-300 ease-out"
            style={{ width: `${progress}%` }}
          />
        </div>
      </div>
    </div>
  );
}