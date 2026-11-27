import type { MediaSelection } from "../../../packages/sdk/src/content-controls";
import type { ArtworkAttribution } from "../../../packages/sdk/src/artwork-attribution";

export type CommunityCard = {
  artwork: number;
  media: "image" | "video";
  creator?: string;
  creatorId?: number;
  recommender?: string;
  submittedAt?: string;
  createdDay?: string | null;
  models?: readonly string[];
};

export function communityGroups(
  items: Iterable<CommunityCard>,
  filter: MediaSelection,
  models: readonly string[] = [],
): Map<string, CommunityCard[]> {
  const groups = new Map<string, CommunityCard[]>();
  for (const item of items) {
    if (!matchesCommunityFilter(item, filter, models)) continue;
    const name = item.creator?.trim().toLowerCase();
    const key = item.creatorId
      ? `id:${item.creatorId}`
      : name
        ? `name:${name}`
        : `artwork:${item.artwork}`;
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return groups;
}

export function communityModels(item: CommunityCard): readonly string[] {
  return item.models?.length ? item.models : ["Unknown"];
}

export function matchesCommunityFilter(
  item: CommunityCard,
  media: MediaSelection,
  models: readonly string[],
): boolean {
  return (
    (media === "all" || media === item.media) &&
    (!models.length ||
      communityModels(item).some((name) => models.includes(name)))
  );
}

export function communityModelCounts(
  items: Iterable<CommunityCard>,
  media: MediaSelection,
): Map<string, number> {
  const counts = new Map<string, number>();
  for (const artwork of items) {
    if (media !== "all" && media !== artwork.media) continue;
    for (const name of new Set(communityModels(artwork)))
      counts.set(name, (counts.get(name) ?? 0) + 1);
  }
  return counts;
}

export function communityCredit(
  item?: CommunityCard,
): ArtworkAttribution | undefined {
  if (!item?.recommender) return;
  return { name: item.recommender, timestamp: item.submittedAt };
}
