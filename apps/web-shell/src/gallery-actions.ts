import { appendGalleryWindow, type GalleryWindow } from "./gallery";
import { readingScope } from "./reading-session";
import { scopedAccountAction } from "./account-recovery";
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
  return scopedAccountAction(
    `/api/app-gallery-actions?${params}`,
    request,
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
  return scopedAccountAction(
    `/api/app-gallery-actions?${params}`,
    request,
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
  const scope = readingScope();
  renderAccountActions(
    parent,
    (command) => {
      const scoped = new URLSearchParams(params);
      if (command?.kind === "reaction") scoped.set("confirm_totals", "true");
      return scopedAccountAction<AccountActionState>(
        `/api/app-gallery-actions?${scoped}`,
        request,
        command,
        scope,
      );
    },
    loadImmediately,
    observed,
  );
}
