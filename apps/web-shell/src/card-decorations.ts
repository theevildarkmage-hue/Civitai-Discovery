import type {
  CardDecoration,
  renderArtworkCard,
} from "../../../packages/sdk/src/artwork-card";

type Read = <T>(path: string) => Promise<T>;

export function originalCover(source: string): string | undefined {
  const url = new URL(source, location.origin);
  if (
    url.origin !== location.origin ||
    url.pathname !== "/api/app-media" ||
    url.searchParams.get("cover") !== "true" ||
    url.searchParams.has("original_cover")
  )
    return;
  url.searchParams.set("original_cover", "true");
  return url.pathname + url.search;
}

export async function readCardDecorations(
  request: Read,
  scope: URLSearchParams,
  ids: Iterable<number>,
) {
  const batch = new URLSearchParams(scope);
  for (const id of ids) batch.append("artwork", String(id));
  return (
    await request<{ cards: Record<string, CardDecoration> }>(
      `/api/app-gallery-decorations?${batch}`,
    )
  ).cards;
}

export function decorateCardPage(
  scope: URLSearchParams,
  cards: ReadonlyMap<number, ReturnType<typeof renderArtworkCard>>,
  values: Record<string, CardDecoration>,
): Map<HTMLElement, string> {
  const photos = new Map<HTMLElement, string>();
  for (const [id, card] of cards) {
    const fields = values[String(id)];
    if (!fields) continue;
    const photo = new URLSearchParams(scope);
    photo.set("artwork", String(id));
    const avatar = card.decorate(
      id,
      fields,
      fields.avatar ? `/api/app-gallery-avatar?${photo}` : undefined,
    );
    if (avatar) photos.set(avatar.frame, avatar.source);
  }
  return photos;
}
