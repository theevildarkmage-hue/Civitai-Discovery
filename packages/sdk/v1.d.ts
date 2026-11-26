/** Version 1 data-only Discovery module declarations. */
export type Permission = "archive.read" | "events.publish" | "events.subscribe" | "settings.write";

export type Block =
  | { kind: "text"; title: string; body: string }
  | { kind: "archive"; title: string; maximum?: 4 | 8 | 12 }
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
  screen: Block[];
}
