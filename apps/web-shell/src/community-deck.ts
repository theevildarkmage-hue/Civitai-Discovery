import type { MediaSelection } from "../../../packages/sdk/src/content-controls";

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

const creditDate = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

export function communityCredit(item?: CommunityCard): string | undefined {
  if (!item?.recommender) return;
  const date = item.submittedAt && new Date(item.submittedAt);
  const stamp =
    date && Number.isFinite(date.getTime()) ? creditDate.format(date) : "";
  return `Recommended by ${item.recommender}${stamp ? ` · ${stamp}` : ""}`;
}
