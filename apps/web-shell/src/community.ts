import {
  ArtworkDeck,
  renderArtworkCard,
  watchArtworkCovers,
  type ArtworkExclusion,
  type ArtworkReactionAction,
} from "../../../packages/sdk/src/artwork-card";
import type { CreatorFollowAction } from "../../../packages/sdk/src/creator-follow";
import { cardMenu, type CardMenuCapabilities } from "./card-menu";
import { decorateCardPage, readCardDecorations } from "./card-decorations";
import {
  mediaFilter,
  type MediaSelection,
} from "../../../packages/sdk/src/content-controls";
import {
  openArtworkDialog,
  renderArtworkDetailMedia,
} from "../../../packages/sdk/src/artwork-detail";
import { renderArtworkFacts } from "../../../packages/sdk/src/artwork-facts";
import { releaseArtworkMedia } from "../../../packages/sdk/src/artwork-media";
import { readArtworkFacts } from "./artwork-facts-request";

type Media = "image" | "video";
type Card = {
  artwork: number;
  media: Media;
  creator?: string;
  recommender?: string;
  submittedAt?: string;
  createdDay?: string | null;
};
type Quota = { used: number; limit: number; resetsAt: string };
type State = {
  state: string;
  quota?: Quota;
  items?: Card[];
  more?: string | null;
  submissions?: boolean;
  reporting?: boolean;
  item?: Card;
  intent?: string;
  previewHidden?: boolean;
};
type Request = <T>(
  path: string,
  body?: unknown,
  options?: { signal?: AbortSignal },
) => Promise<T>;

const messages: Record<string, string> = {
  unavailable: "Community is temporarily unavailable.",
  reconnect:
    "Community needs a fresh sign-in. Sign out from Discovery and sign in again.",
  denied: "This verified account cannot access this Community operation.",
  expired: "This review or page expired. Refresh and try again.",
  busy: "Community is busy. Wait a moment and try again.",
  "read-only": "Community submissions are paused.",
  "member-quota": "You’ve used all three recommendations for this UTC week.",
  "creator-quota":
    "This creator has already been featured three times this UTC week.",
  duplicate: "This artwork has already been recommended.",
  "own-artwork": "Recommend another creator’s work, not your own.",
  "artwork-unavailable":
    "This artwork is unavailable or excluded by your content controls.",
};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function button(label: string, run: () => void) {
  const el = node("button", label);
  el.type = "button";
  el.addEventListener("click", run);
  return el;
}

function artworkId(value: string): number | null {
  const raw = value.trim();
  let id = raw;
  if (!/^[1-9][0-9]{0,15}$/.test(id)) {
    try {
      const url = new URL(raw);
      if (
        url.protocol !== "https:" ||
        !["civitai.com", "www.civitai.com", "civitai.red"].includes(url.host) ||
        url.username ||
        url.password
      )
        return null;
      id = /^\/images\/([1-9][0-9]{0,15})\/?$/.exec(url.pathname)?.[1] ?? "";
    } catch {
      return null;
    }
  }
  const parsed = Number(id);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function renderCommunity(
  section: HTMLElement,
  app: string,
  media: boolean,
  request: Request,
  actions: CardMenuCapabilities,
  decorations: boolean,
  facts: boolean,
  react?: ArtworkReactionAction,
  follow?: CreatorFollowAction,
) {
  const status = node("p");
  status.setAttribute("role", "status");
  const browse = node("div");
  const controls = node("div");
  const contribution = node("div");
  section.append(status, controls, browse, contribution);
  const endpoint = `/api/app-community?app_id=${encodeURIComponent(app)}`;
  let generation = 0;
  let localFilter: MediaSelection = "all";
  let disposeCards: (() => void) | undefined;
  let activeCursor: string | null = null;
  const menu = cardMenu(
    app,
    (query) => query.set("surface", "community"),
    request,
    actions,
  );

  async function execute(path: string, body?: unknown): Promise<State> {
    try {
      return await request<State>(path, body);
    } catch {
      return { state: "unavailable" };
    }
  }

  function show(target: HTMLElement, state: State) {
    target.textContent =
      messages[state.state] ?? "Community is temporarily unavailable.";
  }

  function mediaSource(card: Card, intent?: string, poster = false) {
    const url = new URLSearchParams({
      app_id: app,
      community: "true",
      artwork: String(card.artwork),
    });
    if (intent) url.set("intent", intent);
    if (poster) url.set("poster", "true");
    return `/api/app-media?${url}`;
  }

  function previewFor(
    frame: HTMLElement,
    card: Card,
    intent?: string,
  ): HTMLElement {
    const preview = node("div");
    frame.append(preview);
    renderArtworkDetailMedia(preview, {
      kind: card.media,
      creator: card.creator ?? "Community creator",
      media: mediaSource(card, intent),
      autoVideo: !intent,
      poster:
        !intent && card.media === "video"
          ? mediaSource(card, undefined, true)
          : undefined,
    });
    return preview;
  }

  function detail(
    card: Card,
    report: boolean,
    trigger: HTMLButtonElement,
    exclusion?: ArtworkExclusion,
  ) {
    const { dialog, frame, onDispose, close } = openArtworkDialog(
      section,
      `Artwork by ${card.creator}`,
      trigger,
      exclusion?.focus,
    );
    let moderation: HTMLElement | undefined;
    const preview = media ? previewFor(frame, card) : undefined;
    if (preview) onDispose(() => releaseArtworkMedia(preview));
    if (facts) {
      const section = node("section");
      frame.append(section);
      const query = new URLSearchParams({
        app_id: app,
        community: "true",
        artwork: String(card.artwork),
      });
      onDispose(
        renderArtworkFacts(section, {
          artwork: card.artwork,
          full: media ? mediaSource(card) : undefined,
          read: (signal) => readArtworkFacts(request, query, signal),
          onFiltered: () => {
            if (preview) {
              releaseArtworkMedia(preview);
              preview.remove();
            }
            moderation?.remove();
            exclusion?.remove();
            close.focus();
          },
        }),
      );
    }
    if (report) {
      const label = node("label", "Report reason");
      const picker = node("select");
      for (const [value, text] of [
        ["inappropriate", "Inappropriate content"],
        ["abuse", "Abuse"],
        ["ownership", "Ownership concern"],
        ["unavailable", "Artwork unavailable"],
      ] as const) {
        const choice = node("option", text);
        choice.value = value;
        picker.append(choice);
      }
      label.append(picker);
      const note = node("p");
      note.setAttribute("role", "status");
      const send = button("Send report", async () => {
        send.disabled = true;
        const result = await execute(endpoint, {
          action: "report",
          artwork: card.artwork,
          reason: picker.value,
        });
        if (!dialog.isConnected) return;
        if (result.state === "reported") note.textContent = "Report recorded.";
        else show(note, result);
      });
      moderation = node("div");
      moderation.className = "community-controls";
      moderation.append(label, send, note);
      frame.append(moderation);
    }
  }

  function form() {
    const panel = node("section");
    panel.className = "profile-panel community-contribute";
    const input = node("input");
    input.maxLength = 240;
    const label = node("label", "Civitai artwork URL or ID");
    label.append(input);
    const feedback = node("p");
    feedback.setAttribute("role", "status");
    const verify = button("Review recommendation", async () => {
      const artwork = artworkId(input.value);
      if (artwork === null) {
        feedback.textContent =
          "Enter a Civitai artwork link or its numeric ID.";
        return;
      }
      verify.disabled = true;
      feedback.textContent = "Checking artwork and eligibility…";
      const result = await execute(endpoint, { action: "verify", artwork });
      if (!panel.isConnected) return;
      verify.disabled = false;
      if (!result.item || !result.intent || result.state !== "review") {
        show(feedback, result);
        return;
      }
      const review = result.item;
      const { dialog, frame, onDispose } = openArtworkDialog(
        section,
        "Review recommendation",
        verify,
      );
      feedback.textContent = "";
      frame.append(
        node(
          "p",
          result.previewHidden
            ? "This artwork can be recommended, but its preview is hidden by your viewing ratings."
            : `Recommend this ${review.media} by ${review.creator}?`,
        ),
      );
      if (media && !result.previewHidden) {
        const preview = previewFor(frame, review, result.intent);
        onDispose(() => releaseArtworkMedia(preview));
      }
      const note = node("p");
      note.setAttribute("role", "status");
      const confirm = button("Submit recommendation", async () => {
        confirm.disabled = true;
        const submitted = await execute(endpoint, {
          action: "recommend",
          intent: result.intent,
        });
        if (!dialog.isConnected) return;
        if (submitted.state === "submitted") {
          dialog.close();
          void load(null, "Recommendation submitted.");
        } else show(note, submitted);
      });
      frame.append(confirm, note);
    });
    panel.append(node("h5", "Recommend artwork"), label, verify, feedback);
    return panel;
  }

  async function load(cursor: string | null, notice = "") {
    const version = ++generation;
    activeCursor = cursor;
    status.textContent = "Loading Community…";
    disposeCards?.();
    controls.replaceChildren();
    browse.replaceChildren();
    contribution.replaceChildren();
    const state = await execute(
      cursor ? `${endpoint}&cursor=${encodeURIComponent(cursor)}` : endpoint,
    );
    if (!section.isConnected || version !== generation) return;
    if (state.state !== "ready" || !state.items || !state.quota) {
      show(status, state);
      controls.append(button("Try again", () => void load(null)));
      return;
    }
    const quota = state.quota;
    const reset = new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    }).format(new Date(quota.resetsAt));
    status.textContent = [
      notice,
      `${quota.used} of ${quota.limit} recommendations used this UTC week. Resets ${reset} UTC.`,
      !state.submissions ? "New recommendations are unavailable." : "",
    ]
      .filter(Boolean)
      .join(" ");
    const filter = mediaFilter("Media on this page", localFilter);
    controls.className = "community-controls";
    controls.append(
      filter.label,
      button(
        cursor ? "Start over" : "Refresh recommendations",
        () => void load(null),
      ),
    );
    const cards = node("div");
    cards.className = "community-cards sdk-artwork-grid";
    const deck = new ArtworkDeck(
      section,
      document.getElementById("navigation") ?? undefined,
    );
    let releasePhotos: ReturnType<typeof watchArtworkCovers> | undefined;
    disposeCards = () => {
      releasePhotos?.();
      deck.dispose();
    };
    const sources = new Map<HTMLElement, string>();
    let revision = 0;
    const excluded = new Set<number>();
    const scope = new URLSearchParams({ app_id: app, community: "true" });
    browse.append(cards);
    function paint() {
      const active = ++revision;
      deck.stop();
      releasePhotos?.();
      releasePhotos = undefined;
      cards.replaceChildren();
      const lookup = new Map<number, ReturnType<typeof renderArtworkCard>>();
      for (const card of state.items ?? []) {
        if (excluded.has(card.artwork)) continue;
        if (localFilter !== "all" && localFilter !== card.media) continue;
        const inlineVideo = media && card.media === "video";
        const rendered = renderArtworkCard(
          {
            id: card.artwork,
            creator: card.creator ?? "Community creator",
            media_type: card.media,
            createdDay: card.createdDay,
            hasMedia: inlineVideo,
            works: 1,
          },
          {
            density: "compact",
            autoPlay: inlineVideo,
            react,
            follow,
            media: inlineVideo ? () => mediaSource(card) : undefined,
            poster: inlineVideo
              ? () => mediaSource(card, undefined, true)
              : undefined,
            menu,
            focusFallback: filter.select,
            removed: (_artwork, reason) => {
              if (reason === "filtered" && !cards.childElementCount)
                cards.append(
                  node("p", "No eligible recommendations remain on this page."),
                );
            },
            subtitle: card.recommender
              ? `Recommended by ${card.recommender}`
              : undefined,
            open: (_, trigger, _carousel, _update, _unavailable, exclusion) =>
              detail(
                card,
                !!state.reporting,
                trigger,
                exclusion && {
                  remove: () => {
                    excluded.add(card.artwork);
                    exclusion.remove();
                  },
                  focus: exclusion.focus,
                },
              ),
          },
          deck,
          sources,
        );
        cards.append(rendered.element);
        lookup.set(card.artwork, rendered);
      }
      releasePhotos = watchArtworkCovers(section, sources);
      if (decorations && lookup.size) {
        void readCardDecorations(request, scope, lookup.keys())
          .then((response) => {
            if (
              version === generation &&
              active === revision &&
              cards.isConnected
            )
              releasePhotos?.add(decorateCardPage(scope, lookup, response));
          })
          .catch(() => undefined);
      }
      if (!cards.childElementCount)
        cards.append(
          node(
            "p",
            "No recommendations match your current filters on this page.",
          ),
        );
    }
    filter.select.addEventListener("change", () => {
      localFilter = filter.value();
      paint();
    });
    paint();
    const next = state.more;
    if (next)
      browse.append(button("Next recommendations", () => void load(next)));
    if (state.submissions) contribution.append(form());
  }

  const lifetime = new AbortController();
  window.addEventListener(
    "discovery-content-change",
    () => {
      if (section.isConnected && !section.closest("[hidden]"))
        void load(activeCursor);
    },
    { signal: lifetime.signal },
  );
  const watch = new MutationObserver(() => {
    if (section.isConnected) return;
    lifetime.abort();
    disposeCards?.();
    watch.disconnect();
  });
  if (section.parentElement)
    watch.observe(section.parentElement, { childList: true });
  void load(null);
}
