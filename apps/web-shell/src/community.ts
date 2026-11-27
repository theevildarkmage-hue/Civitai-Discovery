import {
  ArtworkDeck,
  renderArtworkCard,
  watchArtworkCovers,
  type ArtistArtwork,
  type ArtworkCarousel,
  type ArtworkExclusion,
  type ArtworkReactionAction,
  type ArtworkSelection,
} from "../../../packages/sdk/src/artwork-card";
import type { CreatorFollowAction } from "../../../packages/sdk/src/creator-follow";
import { cardMenu, type CardMenuCapabilities } from "./card-menu";
import {
  decorateCardPage,
  originalCover,
  readCardDecorations,
} from "./card-decorations";
import {
  mediaFilter,
  type MediaSelection,
} from "../../../packages/sdk/src/content-controls";
import {
  attachArtworkNavigation,
  openArtworkDialog,
  renderArtworkDetailMedia,
} from "../../../packages/sdk/src/artwork-detail";
import { renderArtworkFacts } from "../../../packages/sdk/src/artwork-facts";
import { releaseArtworkMedia } from "../../../packages/sdk/src/artwork-media";
import { readArtworkFacts } from "./artwork-facts-request";
import { RequestError } from "./request-error";
import {
  communityCredit,
  communityGroups,
  type CommunityCard as Card,
} from "./community-deck";
type Quota = { used: number; limit: number; resetsAt: string };
type State = {
  state: string;
  quota?: Quota;
  items?: Card[];
  more?: string | null;
  canAppend?: boolean;
  submissions?: boolean;
  reporting?: boolean;
  item?: Card;
  intent?: string;
  previewHidden?: boolean;
};
type Notice = {
  state: string;
  count?: number;
  capped?: boolean;
  restored?: boolean;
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
  const updates = node("div");
  updates.className = "community-notice";
  updates.setAttribute("role", "status");
  updates.hidden = true;
  section.append(status, controls, browse, contribution, updates);
  const endpoint = `/api/app-community?app_id=${encodeURIComponent(app)}`;
  let generation = 0;
  let localFilter: MediaSelection = "all";
  let disposeCards: (() => void) | undefined;
  let noticeTimer = 0;
  let noticeRead: AbortController | undefined;
  let readyToProbe = false;
  const menu = cardMenu(
    app,
    (query) => query.set("surface", "community"),
    request,
    actions,
  );

  function viewIsVisible(): boolean {
    return (
      section.isConnected && !section.closest("[hidden]") && !document.hidden
    );
  }

  function cancelNotice(clear = false) {
    window.clearTimeout(noticeTimer);
    noticeRead?.abort();
    noticeRead = undefined;
    if (clear) updates.hidden = true;
  }

  function scheduleNotice() {
    window.clearTimeout(noticeTimer);
    if (validNoticeSurface())
      noticeTimer = window.setTimeout(() => void checkNotice(), 60_000);
  }

  function validNoticeSurface() {
    return readyToProbe && viewIsVisible();
  }

  function closeUnverifiedFeed(state: Notice) {
    readyToProbe = false;
    disposeCards?.();
    browse.replaceChildren();
    contribution.replaceChildren();
    controls.replaceChildren(button("Try again", () => void load(null)));
    updates.hidden = true;
    show(status, state);
  }

  async function checkNotice() {
    if (!validNoticeSurface() || noticeRead) return;
    const controller = new AbortController();
    noticeRead = controller;
    try {
      const result = await request<Notice>(
        `${endpoint}&notice=${localFilter}`,
        undefined,
        {
          signal: controller.signal,
        },
      );
      if (controller.signal.aborted || !validNoticeSurface()) return;
      if (result.state === "denied" || result.state === "reconnect") {
        closeUnverifiedFeed(result);
        return;
      }
      if (
        result.state !== "ready" ||
        typeof result.count !== "number" ||
        !Number.isSafeInteger(result.count) ||
        result.count < 0 ||
        result.count > 200
      )
        return;
      const count = result.count;
      updates.hidden = count === 0;
      if (count) {
        const units =
          count === 1 && !result.capped ? "recommendation" : "recommendations";
        const label = `${count}${result.capped ? "+" : ""} ${result.restored ? `${units} available` : `new ${units}`}`;
        updates.replaceChildren(
          node("span", label),
          button("Refresh to show", async () => {
            await load(null);
            if (viewIsVisible())
              window.scrollTo({ top: 0, behavior: "instant" });
          }),
        );
      }
    } catch (error) {
      if (
        !controller.signal.aborted &&
        validNoticeSurface() &&
        error instanceof RequestError &&
        error.httpStatus === 401
      ) {
        closeUnverifiedFeed({ state: "reconnect" });
      }
      // A read failure never changes the cards, notice, or scrolling region.
    } finally {
      if (noticeRead === controller) {
        noticeRead = undefined;
        scheduleNotice();
      }
    }
  }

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

  function mediaSource(
    card: Card,
    intent?: string,
    poster = false,
    cover = false,
  ) {
    const url = new URLSearchParams({
      app_id: app,
      community: "true",
      artwork: String(card.artwork),
    });
    if (intent) url.set("intent", intent);
    if (poster) url.set("poster", "true");
    if (cover) url.set("cover", "true");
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
    artwork: ArtistArtwork,
    carousel: ArtworkCarousel | undefined,
    items: ReadonlyMap<number, Card>,
    exclusion: (id: number) => ArtworkExclusion | undefined,
  ) {
    const { dialog, frame, onDispose, close } = openArtworkDialog(
      section,
      `Artwork by ${card.creator}`,
      trigger,
      () => exclusion(artwork.id)?.focus(),
    );
    const navigation = node("div");
    navigation.className = "actions";
    const panel = node("div");
    panel.className = "community-detail";
    frame.append(navigation, panel);
    let ownedArtwork = artwork.id;
    let stopFacts: (() => void) | undefined;
    let preview: HTMLElement | undefined;
    let stopNav: (() => void) | undefined;

    function release() {
      if (preview) releaseArtworkMedia(preview);
      stopFacts?.();
      stopFacts = undefined;
    }

    function reportFor(current: Card) {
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
          artwork: current.artwork,
          reason: picker.value,
        });
        if (
          !dialog.open ||
          !note.isConnected ||
          ownedArtwork !== current.artwork
        )
          return;
        if (result.state === "reported") note.textContent = "Report recorded.";
        else show(note, result);
      });
      const moderation = node("div");
      moderation.className = "community-controls";
      moderation.append(label, send, note);
      return moderation;
    }

    function paint(current: Card): void {
      release();
      ownedArtwork = current.artwork;
      panel.replaceChildren();
      const credit = communityCredit(current);
      if (credit) panel.append(node("small", credit));
      preview = media ? previewFor(panel, current) : undefined;
      const moderation = report ? reportFor(current) : undefined;
      if (facts) {
        const details = node("section");
        panel.append(details);
        const query = new URLSearchParams({
          app_id: app,
          community: "true",
          artwork: String(current.artwork),
        });
        stopFacts = renderArtworkFacts(details, {
          artwork: current.artwork,
          full: media ? mediaSource(current) : undefined,
          read: (signal) => readArtworkFacts(request, query, signal),
          onFiltered: () => {
            if (preview) {
              releaseArtworkMedia(preview);
              preview.remove();
            }
            moderation?.remove();
            stopNav?.();
            navigation.replaceChildren();
            exclusion(current.artwork)?.remove();
            close.focus();
          },
        });
      }
      if (moderation) panel.append(moderation);
    }

    onDispose(() => {
      release();
      stopNav?.();
    });
    paint(card);
    if (carousel)
      stopNav = attachArtworkNavigation(
        dialog,
        navigation,
        artwork,
        carousel,
        (selected) => {
          const current = items.get(selected.id);
          if (current) paint(current);
        },
      );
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
    readyToProbe = false;
    cancelNotice(true);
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
    let current = state;
    function showQuota(text = "") {
      const quota = current.quota;
      if (!quota) return;
      const reset = new Intl.DateTimeFormat(undefined, {
        month: "short",
        day: "numeric",
        timeZone: "UTC",
      }).format(new Date(quota.resetsAt));
      status.textContent = [
        text,
        `${quota.used} of ${quota.limit} recommendations used this UTC week. Resets ${reset} UTC.`,
        !current.submissions ? "New recommendations are unavailable." : "",
      ]
        .filter(Boolean)
        .join(" ");
    }
    showQuota(notice);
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
    const items = new Map(state.items.map((item) => [item.artwork, item]));
    const mounted = new Map<string, ReturnType<typeof renderArtworkCard>>();
    const scope = new URLSearchParams({ app_id: app, community: "true" });
    const paging = node("div");
    paging.className = "actions";
    const empty = node("p");
    browse.append(cards, empty, paging);

    function choose(params: Record<string, string>) {
      const query = new URLSearchParams({
        app_id: app,
        media_filter: localFilter,
        ...params,
      });
      return request<ArtworkSelection>(`/api/app-community-artwork?${query}`);
    }

    function paint(append = false) {
      const prior = new Map(
        [...mounted].map(([key, rendered]) => [key, rendered.artwork()]),
      );
      if (!append) {
        ++revision;
        deck.stop();
        releasePhotos?.();
        releasePhotos = undefined;
        cards.replaceChildren();
        mounted.clear();
      }
      const active = revision;
      const lookup = new Map<number, ReturnType<typeof renderArtworkCard>>();
      const groups = communityGroups(
        [...items.values()].filter((item) => !excluded.has(item.artwork)),
        localFilter,
      );
      for (const [key, group] of groups) {
        const existing = mounted.get(key);
        if (existing) {
          existing.updateWorks(group.length);
          continue;
        }
        const index = Math.max(
          0,
          group.findIndex((item) => item.artwork === prior.get(key)),
        );
        const card = group[index];
        if (!card) continue;
        const rendered = renderArtworkCard(
          {
            id: card.artwork,
            creator: card.creator ?? "Community creator",
            media_type: card.media,
            createdDay: card.createdDay,
            hasMedia: media,
            works: group.length,
            position: index + 1,
          },
          {
            density: "compact",
            presentation: "auto",
            autoPlay: media,
            react,
            follow,
            media: (id, cover) => {
              const item = items.get(id);
              return item && media
                ? mediaSource(item, undefined, false, cover)
                : undefined;
            },
            poster: (id) => {
              const item = items.get(id);
              return item && media
                ? mediaSource(item, undefined, true)
                : undefined;
            },
            recoverCover: originalCover,
            navigate: (id, destination) =>
              choose({
                artwork: String(id),
                [typeof destination === "number" ? "position" : "step"]:
                  String(destination),
              }),
            reproject: card.creatorId
              ? (_creator, position) =>
                  choose({
                    creator: String(card.creatorId),
                    position: String(position),
                  })
              : undefined,
            readDecoration: decorations
              ? async (id) =>
                  (await readCardDecorations(request, scope, [id]))[String(id)]
              : undefined,
            menu,
            focusFallback: filter.select,
            markUnavailable: (id) => excluded.add(id),
            removed: (artwork, reason) => {
              excluded.add(artwork.id);
              mounted.delete(key);
              if (!cards.childElementCount) {
                empty.hidden = false;
                empty.textContent =
                  reason === "filtered"
                    ? "No eligible recommendations remain on this page."
                    : "No artwork on this page can be previewed.";
              }
            },
            subtitle: (artwork) => communityCredit(items.get(artwork.id)),
            open: (
              artwork,
              trigger,
              carousel,
              _update,
              _unavailable,
              initialExclusion,
            ) => {
              const selected = items.get(artwork.id);
              if (!selected) return;
              detail(
                selected,
                !!current.reporting,
                trigger,
                artwork,
                carousel,
                items,
                (id) => {
                  const handle = carousel?.exclusion(id) ?? initialExclusion;
                  if (!handle) return;
                  return {
                    remove: () => {
                      excluded.add(id);
                      handle.remove();
                    },
                    focus: handle.focus,
                  };
                },
              );
            },
          },
          deck,
          sources,
        );
        cards.append(rendered.element);
        mounted.set(key, rendered);
        lookup.set(card.artwork, rendered);
      }
      if (releasePhotos) releasePhotos.add(new Map(sources));
      else releasePhotos = watchArtworkCovers(section, sources, originalCover);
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
      empty.hidden = Boolean(cards.childElementCount);
      empty.textContent =
        "No recommendations match your current filters on this page.";
    }
    filter.select.addEventListener("change", () => {
      localFilter = filter.value();
      cancelNotice(true);
      scheduleNotice();
      paint();
    });
    paint();
    function pagination() {
      paging.replaceChildren();
      const next = current.more;
      if (!next) return;
      const replacePage = button("Next recommendations", () => void load(next));
      if (current.canAppend) {
        const addPage = button("Load more recommendations", async () => {
          cancelNotice(true);
          addPage.disabled = replacePage.disabled = true;
          const result = await execute(
            `${endpoint}&append=true&cursor=${encodeURIComponent(next)}`,
          );
          if (version !== generation || !paging.isConnected) return;
          if (result.state !== "ready" || !result.items || !result.quota) {
            show(status, result);
            addPage.disabled = replacePage.disabled = false;
            addPage.focus();
            scheduleNotice();
            return;
          }
          for (const item of result.items)
            if (!items.has(item.artwork)) items.set(item.artwork, item);
          current = result;
          scheduleNotice();
          if (!current.submissions) contribution.replaceChildren();
          showQuota("More recommendations loaded.");
          paint(true);
          pagination();
          (
            paging.querySelector<HTMLButtonElement>("button") ?? filter.select
          ).focus({ preventScroll: true });
        });
        paging.append(addPage);
      }
      paging.append(replacePage);
    }
    pagination();
    if (state.submissions) contribution.append(form());
    readyToProbe = true;
    scheduleNotice();
  }

  const lifetime = new AbortController();
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden) cancelNotice();
      else scheduleNotice();
    },
    { signal: lifetime.signal },
  );
  window.addEventListener(
    "discovery-content-change",
    () => {
      if (section.isConnected && !section.closest("[hidden]")) void load(null);
    },
    { signal: lifetime.signal },
  );
  const watch = new MutationObserver(() => {
    if (section.isConnected) return;
    cancelNotice();
    lifetime.abort();
    disposeCards?.();
    watch.disconnect();
  });
  if (section.parentElement)
    watch.observe(section.parentElement, { childList: true });
  void load(null);
}
