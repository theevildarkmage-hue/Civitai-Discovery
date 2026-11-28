import {
  attachArtworkNavigation,
  renderArtworkDetailMedia,
} from "../../../packages/sdk/src/artwork-detail";
import { releaseArtworkMedia } from "../../../packages/sdk/src/artwork-media";
import { renderArtworkFacts } from "../../../packages/sdk/src/artwork-facts";
import { readArtworkFacts } from "./artwork-facts-request";
import type { ArtworkReactionCommand } from "../../../packages/sdk/src/artwork-reactions";
import type {
  BuildSelection,
  BuildStatus,
} from "../../../packages/sdk/src/gallery-build";
import {
  ArtworkDeck,
  renderArtworkCard,
  type ArtworkCarousel,
  type ArtworkExclusion,
  type ReactionUpdate,
} from "../../../packages/sdk/src/artwork-card";
type AppRow = {
  id: string;
  name: string;
  summary: string;
  enabled: boolean;
  permissions: string[];
};
import {
  appendGalleryWindow,
  galleryMedia,
  renderGallery,
  type GalleryWindow,
  type GalleryCard,
  type GalleryPosition,
  type PersonalView,
} from "./gallery";
import { renderHistory, type HistoryCard } from "./history";
import {
  readGalleryPosition,
  readHistoryPosition,
  readingScope,
  rememberReading,
} from "./reading-session";
import {
  accountActions,
  followArtworkCreator,
  reactToArtwork,
} from "./gallery-actions";
import { renderProfile } from "./profile";
import { renderCommunity, type CommunityPosition } from "./community";
import { createPackagePanel } from "./packages";

export type Registry = {
  optional: AppRow[];
  safeMode: boolean;
  communityReady?: boolean;
  rejected?: number;
  packageManagement?: boolean;
};
type Card = {
  id: number;
  creator: string | null;
  media_type: "image" | "video";
  hasMedia: boolean;
};
type ScreenBlock =
  | { kind: "text"; title: string; body: string }
  | {
      kind: "gallery";
      title: string;
      personal_views: PersonalView[];
      social_actions: boolean;
      seen_tracking: boolean;
      card_metadata?: boolean;
      artwork_details?: boolean;
      collection_actions?: boolean;
      hide_artist?: boolean;
      build?: boolean;
    }
  | { kind: "profile"; title: string }
  | {
      kind: "community";
      title: string;
      media: boolean;
      reaction_writes?: boolean;
      follow_writes?: boolean;
      card_metadata?: boolean;
      artwork_details?: boolean;
      collection_actions?: boolean;
      hide_artist?: boolean;
    }
  | {
      kind: "history";
      title: string;
      social_actions: boolean;
      card_metadata?: boolean;
      artwork_details?: boolean;
      collection_actions?: boolean;
      hide_artist?: boolean;
    }
  | { kind: "archive"; title: string; cards: Card[] }
  | { kind: "event"; title: string; topic: string }
  | { kind: "capability"; title: string; resolved: string | null };
type Screen = {
  name: string;
  theme: "mint" | "amber" | "violet";
  screen: ScreenBlock[];
  recentEvent: string | null;
  compact: boolean;
  settingsAllowed: boolean;
  jobSummary: number | null;
  coreProfileTools?: boolean;
};
type RequestJson = <T>(
  path: string,
  body?: unknown,
  options?: { keepalive?: boolean; signal?: AbortSignal },
) => Promise<T>;

const permissionLabels: Record<string, string> = {
  "gallery.recommend": "Prepare artist recommendations from read-only activity",
  "profile.insights": "Summarize your imported Civitai activity on this device",
  "community.read":
    "Read recommendations with your verified Discovery identity",
  "community.contribute": "Submit recommendations and reports when you confirm",
  "history.walk": "Read and remember the oldest work of creators you follow",
  "gallery.history": "Remember creators and artwork you view, on this device",
  "gallery.actions": "Follow creators and set reactions when you choose",
  "artwork.collections":
    "List your image collections and save artwork when you choose",
  "artwork.hide-creator": "Hide an artist on Civitai only when you confirm",
  "artwork.reactions.read": "Show your reaction state on eligible artwork",
  "gallery.personal":
    "Use your saved follows and reactions to rank artists and explain matches",
  "archive.gallery": "Browse allowed creators in the daily archive",
  "archive.build":
    "Collect or rebuild selected archive periods when you choose",
  "archive.read": "Read allowed archive previews",
  "archive.media": "Display allowed photos and videos",
  "jobs.summary": "Refresh a small archive summary in the background",
  "events.publish": "Send app signals",
  "events.subscribe": "Receive app signals",
  "settings.write": "Save this app’s preferences",
};

function node<K extends keyof HTMLElementTagNameMap>(
  kind: K,
  text = "",
): HTMLElementTagNameMap[K] {
  const element = document.createElement(kind);
  element.textContent = text;
  return element;
}

function button(
  title: string,
  onclick: () => void,
  primary = false,
): HTMLButtonElement {
  const action = node("button", title);
  action.type = "button";
  if (primary) action.className = "action";
  action.addEventListener("click", onclick);
  return action;
}

export function createAppPanel(
  request: RequestJson,
  changed: (apps: AppRow[]) => void,
  active: (id?: string) => void,
  onContentChanged: () => void,
  addContentSummary: (section: HTMLElement) => void,
  addCaptureControls: (section: HTMLElement) => void,
  openContentSettings: () => void,
): {
  load: () => void;
  open: (id: string, focus?: boolean) => Promise<void>;
  leave: () => void;
  refresh: (snapshot?: Registry) => Promise<void>;
  capture: () => void;
} {
  const list = document.getElementById("installed-apps")!;
  const surface = document.getElementById("app-surface")!;
  const details = document.querySelector<HTMLDialogElement>("#app-detail")!;
  const detailName = document.getElementById("app-detail-title")!;
  const detailBody = document.getElementById("app-detail-body")!;
  const detailMedia = document.getElementById("app-detail-media")!;
  const actionPanel = document.getElementById("app-account-actions")!;
  const detailNav = document.getElementById("app-detail-navigation")!;
  const detailFacts = document.getElementById("app-detail-facts")!;
  const message = document.getElementById("app-message")!;
  const installNote = document.getElementById("app-install-note")!;
  const feedback = document.getElementById("app-feedback")!;
  let generation = 0;
  const communityBookmarks = new Map<
    string,
    { owner: string; bookmark: CommunityPosition }
  >();
  let activeCommunity:
    | (ReturnType<typeof renderCommunity> & { id: string; owner?: string })
    | undefined;
  function saveCommunity() {
    if (!activeCommunity) return;
    const owner = readingScope();
    const bookmark = activeCommunity.capture();
    if (owner && owner === activeCommunity.owner && bookmark)
      communityBookmarks.set(activeCommunity.id, { owner, bookmark });
    else communityBookmarks.delete(activeCommunity.id);
    activeCommunity.dispose();
    activeCommunity = undefined;
  }
  const histories = new Map<string, ReturnType<typeof renderHistory>>();
  function saveHistory(retire = true) {
    for (const [key, view] of histories) {
      rememberReading(key, view.capture());
      if (retire) view.dispose();
    }
    if (retire) histories.clear();
  }
  let captureGallery:
    { id: string; position: () => GalleryPosition | undefined } | undefined;
  function saveGallery(retire = true) {
    if (!captureGallery) return;
    rememberReading(`gallery:${captureGallery.id}`, captureGallery.position());
    if (retire) captureGallery = undefined;
  }
  window.addEventListener("pagehide", () => {
    saveGallery(false);
    saveHistory(false);
  });
  async function refreshRegistry(snapshot?: Registry): Promise<void> {
    const status = snapshot ?? (await request<Registry>("/api/apps"));
    if (document.getElementById("apps")?.hidden || !surface.hidden) {
      changed(
        status.safeMode ? [] : status.optional.filter((row) => row.enabled),
      );
    } else renderRegistry(status);
  }
  const packagePanel = createPackagePanel(request, () => {
    void refreshRegistry().catch(() => undefined);
  });

  function releaseMedia(): void {
    releaseArtworkMedia(detailMedia);
    stopFacts?.();
    stopFacts = undefined;
    detailFacts.hidden = true;
  }

  let stopDetailNavigation: (() => void) | undefined;
  let stopFacts: (() => void) | undefined;
  let restoreExcludedFocus: (() => void) | undefined;

  function openCard(
    app: string,
    card: Card,
    name: string,
    window?: GalleryWindow,
    social = false,
    carousel?: ArtworkCarousel,
    update?: ReactionUpdate,
    includeFacts = false,
  ): void {
    stopDetailNavigation?.();
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    showCard(
      app,
      card,
      name,
      window,
      undefined,
      () => carousel?.reportMissing(card.id),
      includeFacts,
      carousel?.exclusion(card.id),
    );
    details.showModal();
    if (!window) return;
    if (social) addActions(card.id);
    function addActions(artwork: number) {
      accountActions(
        actionPanel,
        app,
        artwork,
        window,
        request,
        false,
        (state, stats) => update?.(artwork, state, stats),
      );
    }
    if (carousel && "works" in card) {
      stopDetailNavigation = attachArtworkNavigation(
        details,
        detailNav,
        card as GalleryCard,
        carousel,
        (selected) => {
          showCard(
            app,
            selected,
            name,
            window,
            undefined,
            () => carousel.reportMissing(selected.id),
            includeFacts,
            carousel.exclusion(selected.id),
          );
          if (social) addActions(selected.id);
        },
      );
    }
  }

  function openHistory(
    app: string,
    card: HistoryCard,
    mark: () => Promise<void>,
    social: boolean,
    unavailable?: () => void,
    includeFacts = false,
    update?: ReactionUpdate,
    exclusion?: ArtworkExclusion,
  ): void {
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    const params = new URLSearchParams({
      app_id: app,
      artwork: String(card.id),
      history: "true",
    });
    showCard(
      app,
      card,
      card.creator,
      undefined,
      `/api/app-media?${params}`,
      () => {
        details.close();
        unavailable?.();
      },
      includeFacts,
      exclusion,
    );
    const hint = node("span");
    hint.setAttribute("role", "status");
    const read = button("Mark as seen", () => {
      read.disabled = true;
      void mark()
        .then(() => details.close())
        .catch(() => {
          read.disabled = false;
          hint.textContent = "Could not save history progress.";
        });
    });
    detailNav.append(read, hint);
    if (social)
      accountActions(
        actionPanel,
        app,
        card.id,
        undefined,
        request,
        false,
        (state, stats) => update?.(card.id, state, stats),
      );
    details.showModal();
  }

  function showCard(
    app: string,
    card: Card,
    name: string,
    window?: GalleryWindow,
    customUrl?: string,
    unavailable?: () => void,
    includeFacts = false,
    exclusion?: ArtworkExclusion,
  ): void {
    stopFacts?.();
    stopFacts = undefined;
    detailFacts.hidden = !includeFacts;
    detailName.textContent = name;
    detailBody.hidden = false;
    detailBody.textContent = `Collection record ${card.id} · ${card.media_type}`;
    renderArtworkDetailMedia(detailMedia, {
      kind: card.media_type,
      creator: name,
      media: card.hasMedia
        ? (customUrl ?? galleryMedia(app, card.id, window))
        : undefined,
      autoVideo: !!window || !!customUrl,
      poster:
        !card.hasMedia || card.media_type !== "video"
          ? undefined
          : customUrl
            ? `${customUrl}&poster=true`
            : window
              ? galleryMedia(app, card.id, window, false, true)
              : undefined,
      unavailable: () => {
        if (details.open) unavailable?.();
      },
    });
    if (includeFacts) {
      const scoped = new URLSearchParams({
        app_id: app,
        artwork: String(card.id),
      });
      if (window) appendGalleryWindow(scoped, window);
      else if (customUrl) scoped.set("history", "true");
      stopFacts = renderArtworkFacts(detailFacts, {
        artwork: card.id,
        creatorWorks:
          "works" in card && typeof card.works === "number"
            ? card.works
            : undefined,
        full: card.hasMedia
          ? (customUrl ?? galleryMedia(app, card.id, window))
          : undefined,
        read: (signal) => readArtworkFacts(request, scoped, signal),
        onFiltered: () => {
          releaseArtworkMedia(detailMedia);
          detailBody.hidden = true;
          stopDetailNavigation?.();
          detailNav.replaceChildren();
          actionPanel.replaceChildren();
          exclusion?.remove();
          restoreExcludedFocus = exclusion?.focus;
          document.getElementById("app-detail-close")?.focus();
        },
      });
    }
  }

  async function load(): Promise<void> {
    saveGallery();
    saveHistory();
    saveCommunity();
    const current = ++generation;
    active();
    list.hidden = false;
    surface.hidden = true;
    surface.replaceChildren();
    installNote.hidden = false;
    try {
      const status = await request<Registry>("/api/apps");
      if (current !== generation) return;
      renderRegistry(status);
      packagePanel.show(status.packageManagement === true);
      installNote.hidden = status.packageManagement === true;
    } catch {
      message.textContent = "The list of installed apps could not be loaded.";
    }
  }

  function renderRegistry(status: Registry): void {
    changed(
      status.safeMode ? [] : status.optional.filter((row) => row.enabled),
    );
    list.replaceChildren();
    message.hidden = false;
    message.textContent = status.optional.length
      ? "Installed apps are off until you approve their requested permissions."
      : "No optional apps are installed.";
    if (status.safeMode) message.textContent += " Safe Mode is on.";
    if (status.rejected)
      message.textContent +=
        status.rejected === 1
          ? " One invalid package was rejected."
          : ` ${status.rejected} invalid packages were rejected.`;
    for (const row of status.optional) {
      const card = node("article");
      card.className = "discovery-app-card";
      card.append(node("h3", row.name), node("p", row.summary));
      const controls = node("div");
      controls.className = "actions";
      if (row.enabled) {
        controls.append(
          button(`Open ${row.name}`, () => void open(row.id), true),
          button(
            `Disable ${row.name}`,
            () => void apply({ op: "disable", app: row.id }),
          ),
        );
      } else {
        card.append(
          node(
            "p",
            row.permissions.length
              ? `Requests: ${row.permissions.map((key) => permissionLabels[key] ?? key).join("; ")}`
              : "Requests no permissions.",
          ),
        );
        const enable = button(
          `Enable ${row.name}`,
          () =>
            void apply({
              op: "enable",
              app: row.id,
              permissions: row.permissions,
            }),
          true,
        );
        enable.disabled = status.safeMode;
        controls.append(enable);
      }
      card.append(controls);
      list.append(card);
    }
  }

  async function apply(command: object, reload = true): Promise<void> {
    try {
      const state = await request<Registry>("/api/apps", command);
      if (reload) renderRegistry(state);
      feedback.textContent = "App change saved.";
    } catch {
      feedback.textContent = "App operation was denied or unavailable.";
    }
  }

  async function open(id: string, focus = true): Promise<void> {
    saveGallery();
    saveHistory();
    saveCommunity();
    const current = ++generation;
    try {
      const state = await request<Screen>(
        `/api/app-screen?app_id=${encodeURIComponent(id)}`,
      );
      if (current !== generation) return;
      active(id);
      list.hidden = true;
      message.hidden = true;
      installNote.hidden = true;
      packagePanel.hide();
      surface.hidden = false;
      surface.dataset.appTheme = state.theme;
      surface.classList.toggle("compact", state.compact);
      surface.replaceChildren(node("h3", state.name));
      if (state.recentEvent) {
        surface.append(node("p", `Received signal: ${state.recentEvent}`));
      }
      if (state.jobSummary !== null) {
        surface.append(
          node(
            "p",
            `Background summary: ${state.jobSummary} allowed previews.`,
          ),
        );
      }
      if (state.settingsAllowed) {
        surface.append(
          button(
            state.compact ? "Standard cards" : "Compact cards",
            async () => {
              await apply(
                { op: "settings", app: id, compact: !state.compact },
                false,
              );
              await open(id);
            },
          ),
        );
      }
      for (const [index, block] of state.screen.entries()) {
        const section = node("section");
        section.className = "module-block";
        section.append(node("h4", block.title));
        if (block.kind === "text") section.append(node("p", block.body));
        else if (block.kind === "gallery") {
          const remembersPosition = captureGallery === undefined;
          const buildEndpoint = (selection: BuildSelection) =>
            `/api/app-gallery-build?${new URLSearchParams({ app_id: id, ...selection })}`;
          const position = renderGallery(
            section,
            block.personal_views,
            block.seen_tracking,
            id,
            request,
            block.social_actions,
            block.card_metadata === true,
            (card, window, carousel, update) =>
              openCard(
                id,
                card,
                card.creator,
                window,
                block.social_actions,
                carousel,
                update,
                block.artwork_details === true,
              ),
            (area, artwork, window, update) =>
              accountActions(
                area,
                id,
                artwork,
                window,
                request,
                true,
                (state, stats) => update(artwork, state, stats),
              ),
            remembersPosition
              ? readGalleryPosition(`gallery:${id}`)
              : undefined,
            block.collection_actions === true,
            block.hide_artist === true ? onContentChanged : undefined,
            block.social_actions
              ? (
                  window: GalleryWindow,
                  artwork: number,
                  ...command: ArtworkReactionCommand
                ) => reactToArtwork(id, artwork, window, request, ...command)
              : undefined,
            block.social_actions
              ? (window, artwork, desired) =>
                  followArtworkCreator(id, artwork, window, request, desired)
              : undefined,
            block.build
              ? {
                  read: (choice, signal) =>
                    request<BuildStatus>(buildEndpoint(choice), undefined, {
                      signal,
                    }),
                  command: (choice, action) =>
                    request<BuildStatus>(
                      buildEndpoint(choice),
                      action === "rebuild"
                        ? { action, confirmation: choice.day }
                        : { action },
                    ),
                }
              : undefined,
          );
          if (remembersPosition) captureGallery = { id, position };
        } else if (block.kind === "profile") {
          renderProfile(
            section,
            id,
            request,
            state.coreProfileTools
              ? {
                  remove: async () => {
                    const result = await request<{ deleted: boolean }>(
                      "/api/local-discovery-reset",
                      { confirmation: "delete-local-discovery" },
                    );
                    if (!result.deleted)
                      throw new Error("Deletion not confirmed.");
                  },
                  refreshWorkspace: onContentChanged,
                  addContentSummary,
                  addCaptureControls,
                }
              : undefined,
          );
        } else if (block.kind === "community") {
          const saved = communityBookmarks.get(id);
          const view = renderCommunity(
            section,
            id,
            block.media,
            request,
            {
              collections: block.collection_actions === true,
              hideArtist:
                block.hide_artist === true ? onContentChanged : undefined,
            },
            block.card_metadata === true,
            block.artwork_details === true,
            block.reaction_writes === true
              ? (artwork, ...command) =>
                  reactToArtwork(id, artwork, "community", request, ...command)
              : undefined,
            block.follow_writes === true
              ? (artwork, desired) =>
                  followArtworkCreator(
                    id,
                    artwork,
                    "community",
                    request,
                    desired,
                  )
              : undefined,
            saved?.owner === readingScope() ? saved?.bookmark : undefined,
            openContentSettings,
          );
          communityBookmarks.delete(id);
          activeCommunity = { id, owner: readingScope(), ...view };
        } else if (block.kind === "history") {
          const key = `history:${id}:${index}`;
          histories.set(
            key,
            renderHistory(
              section,
              id,
              block.card_metadata === true,
              request,
              (card, mark, unavailable, update, exclusion) =>
                openHistory(
                  id,
                  card,
                  mark,
                  block.social_actions,
                  unavailable,
                  block.artwork_details === true,
                  update,
                  exclusion,
                ),
              {
                collections: block.collection_actions === true,
                hideArtist:
                  block.hide_artist === true ? onContentChanged : undefined,
              },
              block.social_actions
                ? (artwork, ...command) =>
                    reactToArtwork(id, artwork, undefined, request, ...command)
                : undefined,
              block.social_actions
                ? (artwork, desired) =>
                    followArtworkCreator(
                      id,
                      artwork,
                      undefined,
                      request,
                      desired,
                    )
                : undefined,
              readHistoryPosition(key),
            ),
          );
        } else if (block.kind === "archive") {
          const cards = node("div");
          cards.className = "module-cards";
          const deck = new ArtworkDeck(section);
          const sources = new Map<HTMLElement, string>();
          for (const card of block.cards) {
            const name = card.creator || "Unknown creator";
            const rendered = renderArtworkCard(
              { ...card, creator: name, works: 1 },
              {
                density: "compact",
                openLabel: name,
                open: () => openCard(id, card, name),
              },
              deck,
              sources,
            );
            cards.append(rendered.element);
          }
          if (!block.cards.length)
            section.append(node("p", "No allowed archive previews."));
          else section.append(cards);
        } else if (block.kind === "capability") {
          const peer = block.resolved;
          if (!peer)
            section.append(node("p", "Companion capability unavailable."));
          else section.append(button("Open companion", () => void open(peer)));
        } else if (block.kind === "event") {
          section.append(
            button(
              "Publish signal",
              () =>
                void apply(
                  { op: "publish", app: id, topic: block.topic },
                  false,
                ),
            ),
          );
        }
        surface.append(section);
      }
      surface.tabIndex = -1;
      if (focus) surface.focus();
    } catch {
      if (current !== generation) return;
      feedback.textContent = "This app is no longer available.";
      await load();
    }
  }

  document
    .getElementById("app-detail-close")!
    .addEventListener("click", () => details.close());
  window.addEventListener("discovery-content-change", () => {
    if (details.open) details.close();
  });
  details.addEventListener("close", () => {
    stopDetailNavigation?.();
    stopDetailNavigation = undefined;
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    releaseMedia();
    restoreExcludedFocus?.();
    restoreExcludedFocus = undefined;
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && details.open) details.close();
  });
  return {
    load: () => void load(),
    open,
    leave: () => {
      saveGallery();
      saveHistory();
      saveCommunity();
      ++generation;
      surface.replaceChildren();
      surface.hidden = true;
      if (details.open) details.close();
    },
    refresh: refreshRegistry,
    capture: () => {
      saveGallery();
      saveHistory();
      saveCommunity();
    },
  };
}
