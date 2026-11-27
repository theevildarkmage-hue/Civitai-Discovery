import { MAX_SELECTED_MODELS } from "../../../packages/sdk/src/model-picker";
import {
  validViewport,
  type ViewportPosition,
} from "../../../packages/sdk/src/viewport-position";
import {
  calendarDay,
  latestChicagoDay,
} from "../../../packages/sdk/src/archive-calendar";
import type { GalleryPosition } from "./gallery";
import type { HistoryPosition } from "./history";

const prefix = "discovery-reading-position:";
let account: string | undefined;
export const readingScope = () => account;
let disabled = false;
const transient = new Map<string, GalleryPosition | HistoryPosition>();

export function beginReadingSession(scope?: string, allowMemory = false): void {
  transient.clear();
  disabled = !scope && !allowMemory;
  account = scope && /^[\da-f]{32}$/.test(scope) ? scope : undefined;
  try {
    for (let at = sessionStorage.length - 1; at >= 0; at--) {
      const key = sessionStorage.key(at);
      if (
        key?.startsWith(prefix) &&
        (!account || !key.startsWith(`${prefix}${account}:`))
      )
        sessionStorage.removeItem(key);
    }
  } catch {
    // Continue without persisted reading positions when storage is disabled.
  }
}

function get(key: string): unknown {
  if (!account) return transient.get(key);
  try {
    const raw = sessionStorage.getItem(`${prefix}${account}:${key}`);
    return raw && raw.length <= 4096 ? JSON.parse(raw) : transient.get(key);
  } catch {
    return;
  }
}

export function rememberReading(
  key: string,
  position?: GalleryPosition | HistoryPosition,
): void {
  if (disabled) return;
  if (position) transient.set(key, position);
  else transient.delete(key);
  if (!account) return;
  try {
    const target = `${prefix}${account}:${key}`;
    if (position) sessionStorage.setItem(target, JSON.stringify(position));
    else sessionStorage.removeItem(target);
  } catch {
    // Stored position is optional. The active app does not depend on it.
  }
}

function validInteger(
  value: unknown,
  minimum: number,
  maximum: number,
): value is number {
  return (
    typeof value === "number" &&
    Number.isSafeInteger(value) &&
    value >= minimum &&
    value <= maximum
  );
}

function validKey(value: unknown): value is string {
  return typeof value === "string" && /^[\da-f]{16}$/.test(value);
}

export function readGalleryPosition(key: string): GalleryPosition | undefined {
  const value = get(key);
  if (!value || typeof value !== "object") return;
  const parsed = value as Partial<GalleryPosition>;
  const scope = parsed.window;
  if (
    !validViewport(parsed.viewport) ||
    !validKey(parsed.representatives) ||
    !validKey(parsed.leading) ||
    !validInteger(parsed.offset, 0, 12_000) ||
    parsed.offset % 12 ||
    !validInteger(parsed.pages, 1, 1001) ||
    typeof parsed.view !== "string" ||
    !["popular", "new", "followed", "for-you", "emerging"].includes(
      parsed.view,
    ) ||
    !scope ||
    typeof scope !== "object" ||
    typeof scope.day !== "string" ||
    !calendarDay(scope.day) ||
    scope.day < "2000-01-01" ||
    scope.day > latestChicagoDay() ||
    !["all", "morning", "evening"].includes(scope.segment) ||
    !["all", "image", "video"].includes(scope.mediaFilter) ||
    !Array.isArray(scope.selectedModels) ||
    scope.selectedModels.length > MAX_SELECTED_MODELS ||
    !scope.selectedModels.every(
      (item: unknown) =>
        typeof item === "string" &&
        item.length >= 1 &&
        item.length <= 200 &&
        !/[\u0000-\u001f\u007f]/u.test(item),
    )
  )
    return;
  return {
    view: parsed.view,
    window: { ...scope, model: null },
    offset: parsed.offset,
    representatives: parsed.representatives,
    leading: parsed.leading,
    pages: parsed.pages,
    viewport: parsed.viewport,
  };
}

export function readHistoryPosition(key: string): HistoryPosition | undefined {
  const value = get(key);
  if (!value || typeof value !== "object") return;
  const parsed = value as Partial<HistoryPosition>;
  if (
    !validViewport(parsed.viewport) ||
    !validKey(parsed.representatives) ||
    !validInteger(parsed.offset, 0, 12_000) ||
    !Array.isArray(parsed.after) ||
    parsed.after.length > 8 ||
    !parsed.after.every(
      (cursor: unknown, index: number) =>
        (index === 0 && cursor === null) ||
        validInteger(cursor, 1, Number.MAX_SAFE_INTEGER),
    ) ||
    (parsed.creator !== undefined &&
      !validInteger(parsed.creator, 1, Number.MAX_SAFE_INTEGER)) ||
    (parsed.creator === undefined && parsed.after.length > 0)
  )
    return;
  return {
    creator: parsed.creator,
    viewport: parsed.viewport as ViewportPosition,
    offset: parsed.offset,
    after: parsed.after,
    representatives: parsed.representatives,
  };
}
