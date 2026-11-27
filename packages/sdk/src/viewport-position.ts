/** Compact comparison key for an already authorized local layout, never an access proof. */
export function layoutKey(ids: readonly number[]): string {
  let signature = 14695981039346656037n;
  for (const id of ids) {
    for (const unit of `${id},`)
      signature = BigInt.asUintN(
        64,
        (signature ^ BigInt(unit.charCodeAt(0))) * 1099511628211n,
      );
  }
  return signature.toString(16).padStart(16, "0");
}

export type ViewportPosition = {
  scroll: number;
  width: number;
  height: number;
  size: string;
};

function currentCardSize(): string {
  return document.documentElement.dataset.artworkSize ?? "large";
}

export function captureViewport(): ViewportPosition {
  return {
    scroll: Math.max(0, Math.round(window.scrollY)),
    width: innerWidth,
    height: innerHeight,
    size: currentCardSize(),
  };
}

export function restoreViewport(
  position: ViewportPosition | undefined,
  matched: boolean,
): void {
  window.scrollTo({
    top: matched && sameViewport(position) ? position.scroll : 0,
    behavior: "instant",
  });
}

export function sameViewport(
  position?: ViewportPosition,
): position is ViewportPosition {
  return Boolean(
    position &&
    position.width === innerWidth &&
    position.height === innerHeight &&
    position.size === currentCardSize(),
  );
}

export function validViewport(value: unknown): value is ViewportPosition {
  if (!value || typeof value !== "object") return false;
  const position = value as Partial<ViewportPosition>;
  return (
    typeof position.scroll === "number" &&
    Number.isInteger(position.scroll) &&
    position.scroll >= 0 &&
    position.scroll <= 20_000_000 &&
    typeof position.width === "number" &&
    Number.isInteger(position.width) &&
    position.width >= 0 &&
    position.width <= 30_000 &&
    typeof position.height === "number" &&
    Number.isInteger(position.height) &&
    position.height >= 0 &&
    position.height <= 30_000 &&
    typeof position.size === "string" &&
    ["small", "medium", "large"].includes(position.size)
  );
}
