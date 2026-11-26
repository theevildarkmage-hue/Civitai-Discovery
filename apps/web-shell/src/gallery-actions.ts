import { appendGalleryWindow, type GalleryWindow } from "./gallery";
import {
  accountActions as renderAccountActions,
  type AccountActionState,
} from "../../../packages/sdk/src/account-actions";

export function accountActions(
  parent: HTMLElement,
  app: string,
  artwork: number,
  window: GalleryWindow | undefined,
  request: <T>(path: string, body?: unknown) => Promise<T>,
  loadImmediately = false,
  observed?: (state: readonly string[] | null) => void,
): void {
  const params = new URLSearchParams({ app_id: app, artwork: String(artwork) });
  if (window) appendGalleryWindow(params, window);
  else params.set("history", "true");
  renderAccountActions(
    parent,
    (command) =>
      request<AccountActionState>(
        `/api/app-gallery-actions?${params}`,
        command,
      ),
    loadImmediately,
    observed,
  );
}
