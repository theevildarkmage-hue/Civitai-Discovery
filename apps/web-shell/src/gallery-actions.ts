import { appendGalleryWindow, type GalleryWindow } from "./gallery";
import type { ArtworkReactionCommand } from "../../../packages/sdk/src/artwork-reactions";
import {
  accountActions as renderAccountActions,
  type AccountActionState,
} from "../../../packages/sdk/src/account-actions";

type Request = <T>(path: string, body?: unknown) => Promise<T>;

function target(
  app: string,
  artwork: number,
  window?: GalleryWindow | "community",
): URLSearchParams {
  const params = new URLSearchParams({ app_id: app, artwork: String(artwork) });
  if (window === "community") params.set("community", "true");
  else if (window) appendGalleryWindow(params, window);
  else params.set("history", "true");
  return params;
}

export function reactToArtwork(
  app: string,
  artwork: number,
  window: GalleryWindow | "community" | undefined,
  request: Request,
  ...command: ArtworkReactionCommand
): Promise<AccountActionState> {
  const params = target(app, artwork, window);
  params.set("confirm_totals", "true");
  const payload = command.length
    ? { kind: "reaction", reaction: command[0], desired: command[1] }
    : undefined;
  return request<AccountActionState>(
    `/api/app-gallery-actions?${params}`,
    payload,
  );
}

export function followArtworkCreator(
  app: string,
  artwork: number,
  window: GalleryWindow | "community" | undefined,
  request: Request,
  desired?: boolean,
): Promise<AccountActionState> {
  const params = target(app, artwork, window);
  params.set("follow_control", "true");
  return request<AccountActionState>(
    `/api/app-gallery-actions?${params}`,
    desired === undefined ? undefined : { kind: "follow", desired },
  );
}

export function accountActions(
  parent: HTMLElement,
  app: string,
  artwork: number,
  window: GalleryWindow | undefined,
  request: Request,
  loadImmediately = false,
  observed?: (
    state: readonly string[] | null,
    stats?: Readonly<Record<string, number>>,
  ) => void,
): void {
  const params = target(app, artwork, window);
  renderAccountActions(
    parent,
    (command) => {
      const scoped = new URLSearchParams(params);
      if (command?.kind === "reaction") scoped.set("confirm_totals", "true");
      return request<AccountActionState>(
        `/api/app-gallery-actions?${scoped}`,
        command,
      );
    },
    loadImmediately,
    observed,
  );
}
