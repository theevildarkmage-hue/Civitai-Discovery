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
};

export function communityGroups(
  items: Iterable<CommunityCard>,
  filter: MediaSelection,
): Map<string, CommunityCard[]> {
  const groups = new Map<string, CommunityCard[]>();
  for (const item of items) {
    if (filter !== "all" && filter !== item.media) continue;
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

export function communityCredit(
  item?: CommunityCard,
): ArtworkAttribution | undefined {
  if (!item?.recommender) return;
  return { name: item.recommender, timestamp: item.submittedAt };
}
