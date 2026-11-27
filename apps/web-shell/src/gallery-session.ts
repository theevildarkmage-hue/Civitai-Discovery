import { MAX_SELECTED_MODELS } from "../../../packages/sdk/src/model-picker";
import {
  calendarDay,
  latestChicagoDay,
  type ArchiveSegment,
} from "../../../packages/sdk/src/archive-calendar";

const prefix = "discovery-gallery-window:";

type Selection = {
  day: string;
  segment: ArchiveSegment;
  view: string;
  models: string[];
};

export function readGallerySelection(app: string): Selection | undefined {
  try {
    const raw = sessionStorage.getItem(prefix + app);
    if (!raw || raw.length > 8_192) return;
    const value: unknown = JSON.parse(raw);
    if (typeof value !== "object" || value === null) return;
    const { day, segment, view, models } = value as Partial<Selection>;
    if (
      typeof day !== "string" ||
      !calendarDay(day) ||
      day < "2000-01-01" ||
      day > latestChicagoDay() ||
      (segment !== "all" && segment !== "morning" && segment !== "evening") ||
      typeof view !== "string" ||
      view.length > 24 ||
      !Array.isArray(models) ||
      models.length > MAX_SELECTED_MODELS ||
      !models.every(
        (name: unknown) =>
          typeof name === "string" &&
          name.length > 0 &&
          name.length <= 200 &&
          !/[\u0000-\u001f\u007f]/u.test(name),
      )
    )
      return;
    return { day, segment, view, models: [...new Set(models)] };
  } catch {
    return;
  }
}

export function saveGallerySelection(app: string, selection: Selection): void {
  try {
    sessionStorage.setItem(prefix + app, JSON.stringify(selection));
  } catch {
    // An unavailable browser store does not affect the chosen gallery window.
  }
}

export function clearGallerySelections(): void {
  try {
    for (let index = sessionStorage.length - 1; index >= 0; index--) {
      const key = sessionStorage.key(index);
      if (key?.startsWith(prefix)) sessionStorage.removeItem(key);
    }
  } catch {
    // Sign-out is decided by the server, independently of browser storage.
  }
}
