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
  type PersonalView,
} from "./gallery";
import { renderHistory, type HistoryCard } from "./history";
import { accountActions } from "./gallery-actions";
import { renderProfile } from "./profile";
import { renderCommunity } from "./community";
import { createPackagePanel } from "./packages";

type Registry = {
  optional: AppRow[];
  safeMode: boolean;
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
    }
  | { kind: "profile"; title: string }
  | { kind: "community"; title: string; media: boolean }
  | { kind: "history"; title: string; social_actions: boolean }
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
};
type RequestJson = <T>(path: string, body?: unknown) => Promise<T>;

const permissionLabels: Record<string, string> = {
  "gallery.recommend": "Prepare artist recommendations from read-only activity",
  "profile.insights": "Summarize your imported Civitai activity on this device",
  "community.read":
    "Read recommendations with your verified Discovery identity",
  "community.contribute": "Submit recommendations and reports when you confirm",
  "history.walk": "Read and remember the oldest work of creators you follow",
  "gallery.history": "Remember artists you scroll past, on this device",
  "gallery.actions": "Follow creators and set reactions when you choose",
  "gallery.personal": "Use your saved follows and reactions to rank artists",
  "archive.gallery": "Browse allowed creators in the daily archive",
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
): {
  load: () => void;
  open: (id: string) => Promise<void>;
  leave: () => void;
  refresh: () => Promise<void>;
} {
  const list = document.getElementById("installed-apps")!;
  const surface = document.getElementById("app-surface")!;
  const details = document.querySelector<HTMLDialogElement>("#app-detail")!;
  const detailName = document.getElementById("app-detail-title")!;
  const detailBody = document.getElementById("app-detail-body")!;
  const detailMedia = document.getElementById("app-detail-media")!;
  const actionPanel = document.getElementById("app-account-actions")!;
  const detailNav = document.getElementById("app-detail-navigation")!;
  const message = document.getElementById("app-message")!;
  const installNote = document.getElementById("app-install-note")!;
  const feedback = document.getElementById("app-feedback")!;
  let generation = 0;
  async function refreshRegistry(): Promise<void> {
    const status = await request<Registry>("/api/apps");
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
    for (const source of detailMedia.querySelectorAll("video, img")) {
      if (source instanceof HTMLVideoElement) {
        source.pause();
        source.removeAttribute("src");
        source.load();
      } else {
        source.removeAttribute("src");
      }
    }
    detailMedia.replaceChildren();
  }

  let detailGeneration = 0;

  function openCard(
    app: string,
    card: Card,
    name: string,
    window?: GalleryWindow,
    social = false,
  ): void {
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    showCard(app, card, name, window);
    details.showModal();
    if (!window) return;
    if (social) accountActions(actionPanel, app, card.id, window, request);
    type Detail = Card & { newer: number | null; older: number | null };
    const status = node("span");
    status.setAttribute("role", "status");
    let newer: number | null = null;
    let older: number | null = null;
    const preceding = button("Newer artwork", () => {
      if (newer !== null) void navigate(newer);
    });
    const following = button("Older artwork", () => {
      if (older !== null) void navigate(older);
    });
    detailNav.append(preceding, following, status);

    async function navigate(artwork: number, initial = false): Promise<void> {
      const current = ++detailGeneration;
      newer = null;
      older = null;
      preceding.setAttribute("aria-disabled", "true");
      following.setAttribute("aria-disabled", "true");
      status.textContent = "";
      if (!window) return;
      const params = new URLSearchParams({
        app_id: app,
        artwork: String(artwork),
      });
      appendGalleryWindow(params, window);
      try {
        const result = await request<Detail>(
          `/api/app-gallery-artwork?${params}`,
        );
        if (!details.open || current !== detailGeneration) return;
        if (!initial) {
          const creator =
            result.creator?.toLowerCase() === name.toLowerCase()
              ? name
              : (result.creator ?? name);
          showCard(app, result, creator, window);
          if (social)
            accountActions(actionPanel, app, result.id, window, request);
          status.textContent = `Artwork ${result.id}`;
        }
        newer = result.newer;
        older = result.older;
        preceding.setAttribute("aria-disabled", String(newer === null));
        following.setAttribute("aria-disabled", String(older === null));
      } catch {
        if (details.open && current === detailGeneration)
          status.textContent = "Artwork navigation is unavailable.";
      }
    }
    void navigate(card.id, true);
  }

  function openHistory(
    app: string,
    card: HistoryCard,
    mark: () => Promise<void>,
    social: boolean,
  ): void {
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    const params = new URLSearchParams({
      app_id: app,
      artwork: String(card.id),
      history: "true",
    });
    showCard(app, card, card.creator, undefined, `/api/app-media?${params}`);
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
    if (social) accountActions(actionPanel, app, card.id, undefined, request);
    details.showModal();
  }

  function showCard(
    app: string,
    card: Card,
    name: string,
    window?: GalleryWindow,
    customUrl?: string,
  ): void {
    releaseMedia();
    detailName.textContent = name;
    detailBody.textContent = `Collection record ${card.id} · ${card.media_type}`;
    if (!card.hasMedia) return;
    const url = customUrl ?? galleryMedia(app, card.id, window);
    const media = card.media_type === "video" ? node("video") : node("img");
    if (media instanceof HTMLVideoElement) {
      media.controls = true;
      media.playsInline = true;
      media.preload = "metadata";
      media.setAttribute("aria-label", `Video by ${name}`);
    } else {
      media.alt = `Artwork by ${name}`;
    }
    media.addEventListener("error", () => {
      if (details.open && media.isConnected) {
        detailMedia.replaceChildren(
          node("p", "This preview is not available."),
        );
      }
    });
    detailMedia.append(media);
    media.src = url;
  }

  async function load(): Promise<void> {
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

  async function open(id: string): Promise<void> {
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
      surface.replaceChildren(
        button("Back to installed apps", () => void load()),
        node("h3", state.name),
      );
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
      for (const block of state.screen) {
        const section = node("section");
        section.className = "module-block";
        section.append(node("h4", block.title));
        if (block.kind === "text") section.append(node("p", block.body));
        else if (block.kind === "gallery") {
          renderGallery(
            section,
            block.personal_views,
            block.seen_tracking,
            id,
            request,
            block.social_actions,
            (card, window) =>
              openCard(id, card, card.creator, window, block.social_actions),
          );
        } else if (block.kind === "profile") {
          renderProfile(section, id, request);
        } else if (block.kind === "community") {
          renderCommunity(section, id, block.media, request);
        } else if (block.kind === "history") {
          renderHistory(section, id, request, (card, mark) =>
            openHistory(id, card, mark, block.social_actions),
          );
        } else if (block.kind === "archive") {
          const cards = node("div");
          cards.className = "module-cards";
          for (const card of block.cards) {
            const name = card.creator || "Unknown creator";
            cards.append(button(name, () => openCard(id, card, name)));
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
      surface.focus();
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
    ++detailGeneration;
    detailNav.replaceChildren();
    actionPanel.replaceChildren();
    releaseMedia();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && details.open) details.close();
  });
  return {
    load: () => void load(),
    open,
    leave: () => {
      ++generation;
      surface.replaceChildren();
      surface.hidden = true;
      if (details.open) details.close();
    },
    refresh: refreshRegistry,
  };
}
