/** Version 1 data-only Discovery module declarations. */
export type Permission = "archive.read" | "archive.gallery" | "archive.build" | "gallery.personal" | "gallery.recommend" | "gallery.actions" | "artwork.collections" | "artwork.hide-creator" | "artwork.reactions.read" | "artwork.reactions.write" | "artwork.follow.read" | "artwork.follow.write" | "gallery.history" | "history.walk" | "profile.insights" | "community.read" | "community.contribute" | "archive.media" | "events.publish" | "events.subscribe" | "settings.write" | "jobs.summary";

export type Block =
  | { kind: "text"; title: string; body: string }
  | { kind: "profile"; title: string; social_actions?: boolean }
  | { kind: "community"; title: string; media?: boolean; contribute?: boolean; collection_actions?: boolean; hide_artist?: boolean; reaction_state?: boolean; reaction_writes?: boolean; follow_state?: boolean; follow_writes?: boolean }
  | { kind: "history"; title: string; media?: boolean; social_actions?: boolean; collection_actions?: boolean; hide_artist?: boolean }
  | { kind: "archive"; title: string; maximum?: 4 | 8 | 12; media?: boolean }
  | { kind: "gallery"; title: string; media?: boolean; social_actions?: boolean; collection_actions?: boolean; hide_artist?: boolean; seen_tracking?: boolean; build?: boolean; personal_views?: ("followed" | "new" | "for-you" | "emerging")[] }
  | { kind: "capability"; title: string; target: string }
  | { kind: "event"; title: string; topic: string };

export interface DiscoveryModuleV1 {
  sdk: 1;
  id: string;
  name: string;
  version: string;
  summary: string;
  theme?: "mint" | "amber" | "violet";
  permissions?: Permission[];
  capabilities?: string[];
  subscriptions?: string[];
  job?: { operation: "archive.summary"; every_hours: 12 | 24 } | null;
  screen: Block[];
}
