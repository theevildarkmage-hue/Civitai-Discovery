import { showHideArtist } from "../../../packages/sdk/src/artist-hiding";
import type { ArtworkMenuItem } from "../../../packages/sdk/src/artwork-card";
import {
  showArtworkCollections,
  type CollectionActions,
} from "../../../packages/sdk/src/artwork-collections";

type Request = <T>(path: string, body?: unknown) => Promise<T>;

export type CardMenuCapabilities = {
  collections: boolean;
  hideArtist?: () => void;
};

export function cardMenu(
  app: string,
  scope: (query: URLSearchParams) => void,
  request: Request,
  capabilities: CardMenuCapabilities,
): readonly ArtworkMenuItem[] {
  function endpoint(route: string, artwork: number): string {
    const query = new URLSearchParams({
      app_id: app,
      artwork: String(artwork),
    });
    scope(query);
    return `${route}?${query}`;
  }
  const menu: ArtworkMenuItem[] = [];
  if (capabilities.collections)
    menu.push({
      label: "Add image to collection",
      run: (artwork, trigger, host) => {
        const path = endpoint("/api/app-artwork-collections", artwork.id);
        const actions: CollectionActions = {
          list: () => request(path),
          save: (collection) => request(path, { collection }),
        };
        showArtworkCollections(host, trigger, actions);
      },
    });
  const changed = capabilities.hideArtist;
  if (changed)
    menu.push({
      label: "Hide this artist",
      run: (artwork, trigger, host) =>
        showHideArtist(
          host,
          trigger,
          artwork.creator,
          () =>
            request(endpoint("/api/app-hide-artist", artwork.id), {
              confirmed: true,
            }),
          changed,
        ),
    });
  return menu;
}
