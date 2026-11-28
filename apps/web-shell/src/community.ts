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
import { renderArtworkAttribution } from "../../../packages/sdk/src/artwork-attribution";
import { modelPicker } from "../../../packages/sdk/src/model-picker";
import {
  captureViewport,
  layoutKey,
  restoreViewport,
  type ViewportPosition,
} from "../../../packages/sdk/src/viewport-position";
import { readArtworkFacts } from "./artwork-facts-request";
import { RequestError } from "./request-error";
import {
  communityCredit,
  communityGroups,
  communityModelCounts,
  matchesCommunityFilter,
  type CommunityCard as Card,
} from "./community-deck";
type Quota = { used: number; limit: number | null; resetsAt: string };
type State = {
  state: string;
  quota?: Quota;
  items?: Card[];
  more?: string | null;
  canAppend?: boolean;
  canPrepare?: boolean;
  submissions?: boolean;
  reporting?: boolean;
  alreadyRecorded?: boolean;
  item?: Card;
  intent?: string;
  previewHidden?: boolean;
  reviewRating?: string;
  resumeKey?: string;
  requestedPages?: number;
};
export type CommunityPosition = {
  key: string;
  pages: number;
  media: MediaSelection;
  models: readonly string[];
  layout: string;
  selection: ReadonlyArray<readonly [string, number]>;
  viewport: ViewportPosition;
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
  "member-quota":
    "You’ve used your recommendation allowance for this UTC week.",
  "invalid-request":
    "Community rejected the request. Check it before trying again.",
  "creator-quota":
    "This creator has already been featured three times this UTC week.",
  duplicate: "This artwork has already been recommended.",
  "own-artwork": "Recommend another creator’s work, not your own.",
  "artwork-unavailable":
    "This artwork is unavailable or excluded by your content controls.",
  "recommendation-unconfirmed":
    "Community could not confirm the result. You can check and submit this same review again.",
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
        ![
          "civitai.com",
          "www.civitai.com",
          "civitai.red",
          "www.civitai.red",
        ].includes(url.host) ||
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
  reading?: CommunityPosition,
  openContentSettings?: () => void,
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
  let localFilter: MediaSelection = reading?.media ?? "all";
  let localModels = [...(reading?.models ?? [])];
  let capture: (() => CommunityPosition | undefined) | undefined;
  const activeSurfaces = new Set<HTMLDialogElement>();
  let pageRead: AbortController | undefined;
  let disposeCards: (() => void) | undefined;
  let noticeTimer = 0;
  let noticeRead: AbortController | undefined;
  let readyToProbe = false;
  const reported = new Set<number>();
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
    activeSurfaces.forEach((dialog) => dialog.close());
    disposeCards?.();
    browse.replaceChildren();
    capture = undefined;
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
      const choice = new URLSearchParams({ notice: localFilter });
      for (const model of localModels) choice.append("model", model);
      const result = await request<Notice>(`${endpoint}&${choice}`, undefined, {
        signal: controller.signal,
      });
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

  async function execute(
    path: string,
    body?: unknown,
    signal?: AbortSignal,
  ): Promise<State> {
    try {
      return await request<State>(path, body, signal ? { signal } : undefined);
    } catch (error) {
      if (error instanceof RequestError && error.httpStatus === 401)
        return { state: "reconnect" };
      return { state: "unavailable" };
    }
  }

  function show(target: HTMLElement, state: State, limit?: number | null) {
    target.textContent =
      state.state === "member-quota" && limit === 3
        ? "You’ve used all three recommendations for this UTC week."
        : (messages[state.state] ?? "Community is temporarily unavailable.");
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
    state?: { ready: () => void; failed: () => void },
  ): HTMLElement {
    const preview = node("div");
    frame.append(preview);
    renderArtworkDetailMedia(preview, {
      kind: card.media,
      creator: card.creator ?? "Community creator",
      media: mediaSource(card, intent),
      autoVideo: !intent,
      preview: state,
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
    activeSurfaces.add(dialog);
    onDispose(() => activeSurfaces.delete(dialog));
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
        if (reported.has(current.artwork)) return;
        send.disabled = true;
        picker.disabled = true;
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
        if (result.state === "reported") {
          reported.add(current.artwork);
          send.textContent = "Send report";
          note.textContent = result.alreadyRecorded
            ? "This report was already recorded."
            : "Report recorded.";
        } else {
          show(note, result);
          if (result.state === "unavailable" || result.state === "busy") {
            send.textContent = "Try report again";
            send.disabled = false;
          }
        }
      });
      const moderation = node("div");
      moderation.className = "community-controls";
      if (reported.has(current.artwork)) {
        picker.disabled = true;
        send.disabled = true;
        note.textContent = "Report recorded.";
      }
      moderation.append(label, send, note);
      return moderation;
    }

    function paint(current: Card): void {
      release();
      ownedArtwork = current.artwork;
      panel.replaceChildren();
      const credit = communityCredit(current);
      const attribution = credit ? node("small") : undefined;
      if (attribution) {
        renderArtworkAttribution(attribution, credit);
        panel.append(attribution);
      }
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
            attribution?.remove();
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

  function form(limit?: number | null) {
    const panel = node("section");
    panel.className = "profile-panel community-contribute";
    const input = node("input");
    input.maxLength = 240;
    const label = node("label", "Civitai artwork URL or ID");
    label.append(input);
    const fields = node("div");
    fields.className = "community-review-fields";
    const feedback = node("p");
    feedback.setAttribute("role", "status");
    let surface: ReturnType<typeof openArtworkDialog> | undefined;
    const painting = node("div");
    let checking: AbortController | undefined;
    let timer = 0;
    let cleanup: (() => void) | undefined;
    const verify = button("Review recommendation", () => void checkArtwork());
    fields.append(label, verify, feedback);

    function clearPreview() {
      window.clearTimeout(timer);
      checking?.abort();
      checking = undefined;
      cleanup?.();
      cleanup = undefined;
      painting.replaceChildren();
      verify.disabled = false;
    }

    async function checkArtwork() {
      clearPreview();
      const artwork = artworkId(input.value);
      if (artwork === null) {
        feedback.textContent =
          "Enter a Civitai artwork link or its numeric ID.";
        return;
      }
      if (!surface) {
        surface = openArtworkDialog(section, "Review recommendation", verify);
        const review = surface.dialog;
        activeSurfaces.add(review);
        surface.onDispose(() => activeSurfaces.delete(review));
        surface.frame.append(fields, painting);
        surface.onDispose(() => {
          clearPreview();
          input.readOnly = false;
          feedback.textContent = "";
          panel.append(fields);
          surface = undefined;
          if (panel.isConnected) input.focus();
        });
        input.focus();
      }
      const candidate = input.value.trim();
      const controller = new AbortController();
      checking = controller;
      const scope = AbortSignal.any([controller.signal, lifetime.signal]);
      verify.disabled = true;
      feedback.textContent = "Checking artwork and eligibility…";
      const result = await execute(
        endpoint,
        { action: "verify", artwork },
        scope,
      );
      if (
        !panel.isConnected ||
        !surface?.dialog.open ||
        scope.aborted ||
        checking !== controller ||
        input.value.trim() !== candidate
      )
        return;
      checking = undefined;
      verify.disabled = false;
      if (!result.item || !result.intent || result.state !== "review") {
        show(feedback, result, limit);
        return;
      }
      const review = result.item;
      const { dialog } = surface;
      feedback.textContent = "";
      if (!result.previewHidden) {
        const kind = review.media === "video" ? "video" : "image";
        painting.append(
          node(
            "h5",
            `Civitai ${kind} ${review.artwork}${result.reviewRating ? ` · ${result.reviewRating}` : ""}`,
          ),
        );
      }
      painting.append(
        node(
          "p",
          result.previewHidden
            ? "This artwork can be recommended, but its preview is hidden by your viewing ratings."
            : `Recommend this ${review.media} by ${review.creator}?`,
        ),
      );
      const note = node("p");
      note.setAttribute("role", "status");
      const publicPreview = media && !result.previewHidden;
      let approvedPreview = !publicPreview;
      let verifiedIntent = true;
      let submitting = false;
      const confirm = button("Submit recommendation", async () => {
        if (
          !approvedPreview ||
          !verifiedIntent ||
          submitting ||
          !dialog.open ||
          input.value.trim() !== candidate
        )
          return;
        submitting = true;
        input.readOnly = true;
        verify.disabled = true;
        confirm.disabled = true;
        const submitted = await execute(endpoint, {
          action: "recommend",
          intent: result.intent,
        });
        if (!dialog.isConnected || !confirm.isConnected || !dialog.open) return;
        submitting = false;
        input.readOnly = false;
        verify.disabled = false;
        if (submitted.state === "submitted") {
          dialog.close();
          void load(null, "Recommendation submitted.");
        } else {
          show(note, submitted, limit);
          if (
            submitted.state === "recommendation-unconfirmed" ||
            submitted.state === "busy"
          ) {
            confirm.textContent = "Retry this recommendation";
            confirm.disabled = !approvedPreview;
          } else verifiedIntent = false;
        }
      });
      confirm.disabled = publicPreview;
      if (publicPreview) {
        let preview: HTMLElement | undefined;
        const retry = button("Reload artwork preview", () => mountPreview());
        retry.hidden = true;
        function mountPreview() {
          if (!dialog.open) return;
          approvedPreview = false;
          confirm.disabled = true;
          retry.hidden = true;
          note.textContent = "Loading artwork preview…";
          if (preview) {
            releaseArtworkMedia(preview);
            preview.remove();
          }
          preview = previewFor(painting, review, result.intent, {
            ready: () => {
              if (!dialog.open || !preview?.isConnected) return;
              approvedPreview = true;
              confirm.disabled = submitting || !verifiedIntent;
              retry.hidden = true;
              note.textContent = "Review the artwork before submitting.";
            },
            failed: () => {
              if (!dialog.open || !preview?.isConnected) return;
              approvedPreview = false;
              confirm.disabled = true;
              retry.hidden = false;
              note.textContent = "This preview did not load.";
            },
          });
          painting.insertBefore(preview, confirm);
        }
        painting.append(confirm, retry, note);
        cleanup = () => {
          if (preview) releaseArtworkMedia(preview);
        };
        mountPreview();
      } else painting.append(confirm, note);
    }
    input.addEventListener("input", () => {
      clearPreview();
      feedback.textContent = "";
      if (!surface?.dialog.open || !input.value.trim()) return;
      if (artworkId(input.value) === null) {
        feedback.textContent =
          "Enter a Civitai artwork link or its numeric ID.";
        return;
      }
      feedback.textContent = "Preparing artwork preview…";
      timer = window.setTimeout(() => void checkArtwork(), 500);
    });
    panel.append(node("h5", "Recommend artwork"), fields);
    return panel;
  }

  async function load(
    cursor: string | null,
    notice = "",
    saved?: CommunityPosition,
  ) {
    const version = ++generation;
    pageRead?.abort();
    const controller = new AbortController();
    pageRead = controller;
    const active = () =>
      !controller.signal.aborted &&
      section.isConnected &&
      generation === version;
    const read = (path: string) => execute(path, undefined, controller.signal);
    capture = undefined;
    readyToProbe = false;
    cancelNotice(true);
    status.textContent = "Loading Community…";
    disposeCards?.();
    controls.replaceChildren();
    browse.replaceChildren();
    contribution.replaceChildren();
    let state = await read(
      saved
        ? `${endpoint}&resume=${encodeURIComponent(saved.key)}`
        : cursor
          ? `${endpoint}&cursor=${encodeURIComponent(cursor)}`
          : `${endpoint}&progressive=true`,
    );
    if (!active()) return;
    if (saved && state.state === "expired") {
      // The old receipt never resurrects artwork. Rebuild only from permissions
      // and next cursors verified by the ordinary foreground page broker.
      state = await read(endpoint);
      if (!active()) return;
      if (state.state === "ready" && state.items) {
        const confirmed = new Map(
          state.items.map((item) => [item.artwork, item]),
        );
        for (
          let count = 1;
          count < Math.min(saved.pages, 6) && state.canAppend && state.more;
          count++
        ) {
          const next = await read(
            `${endpoint}&append=true&cursor=${encodeURIComponent(state.more)}`,
          );
          if (!active()) return;
          if (next.state !== "ready" || !next.items) {
            if (next.state === "denied" || next.state === "reconnect") {
              state = next;
              break;
            }
            notice = "Could not recheck every previous page.";
            break;
          }
          for (const item of next.items)
            if (!confirmed.has(item.artwork)) confirmed.set(item.artwork, item);
          state = { ...next, items: [...confirmed.values()] };
        }
      }
    }
    if (state.state !== "ready" || !state.items || !state.quota) {
      show(status, state);
      controls.append(button("Try again", () => void load(null, "", saved)));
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
        quota.limit === null
          ? `${quota.used} recommendations this UTC week. No personal weekly limit.`
          : `${quota.used} of ${quota.limit} recommendations used this UTC week. Resets ${reset} UTC.`,
        !current.submissions ? "New recommendations are unavailable." : "",
      ]
        .filter(Boolean)
        .join(" ");
    }
    showQuota(notice);
    const filter = mediaFilter("Media on this page", localFilter);
    const modelPanel = node("details");
    modelPanel.className = "community-model-filters";
    const modelSummary = node("summary", "Generation filters");
    const modelControls = modelPicker(() => {
      localModels = modelControls.selection();
      updateFilters();
    });
    const reset = button("Clear Community filters", () => {
      localFilter = "all";
      filter.select.value = "all";
      localModels = [];
      updateFilters();
    });
    modelPanel.append(modelSummary, modelControls.root, reset);
    if (openContentSettings) {
      const content = node("div");
      content.className = "community-content-shortcut";
      content.append(
        node("small", "Viewing ratings and hidden content follow Settings."),
        button("Open content settings", openContentSettings),
      );
      modelPanel.append(content);
    }
    controls.className = "community-controls community-browse-toolbar";
    controls.append(
      filter.label,
      modelPanel,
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
      for (const model of localModels) query.append("model", model);
      return request<ArtworkSelection>(`/api/app-community-artwork?${query}`);
    }

    function currentModelOptions() {
      const models = communityModelCounts(
        [...items.values()].filter((row) => !excluded.has(row.artwork)),
        localFilter,
      );
      const labels = [...models]
        .sort(([a, ac], [b, bc]) => bc - ac || a.localeCompare(b))
        .map(([name]) => name);
      modelControls.update(localModels, labels, models);
      modelSummary.textContent = localModels.length
        ? `Generation filters · ${localModels.length}`
        : "Generation filters";
    }

    function layoutIdentity() {
      return layoutKey(
        [...items.values()]
          .filter(
            (item) =>
              !excluded.has(item.artwork) &&
              matchesCommunityFilter(item, localFilter, localModels),
          )
          .map((item) => item.artwork),
      );
    }

    function updateFilters() {
      currentModelOptions();
      cancelNotice(true);
      scheduleNotice();
      paint();
    }

    function paint(append = false, selection?: CommunityPosition["selection"]) {
      const prior = new Map(
        selection ??
          [...mounted].map(
            ([key, rendered]) => [key, rendered.artwork()] as const,
          ),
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
        localModels,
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
            followCreator: card.creatorId,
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
            attribution: (artwork) => communityCredit(items.get(artwork.id)),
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
      empty.textContent = current.canPrepare
        ? "Checking remaining recommendations…"
        : "No recommendations match your current filters on this page.";
    }
    filter.select.addEventListener("change", () => {
      localFilter = filter.value();
      const available = communityModelCounts(items.values(), localFilter);
      localModels = localModels.filter((name) => available.has(name));
      updateFilters();
    });
    const match = Boolean(saved && saved.layout === layoutIdentity());
    currentModelOptions();
    paint(false, match ? saved?.selection : undefined);
    capture = () => {
      if (!current.resumeKey || !current.requestedPages || !active()) return;
      return {
        key: current.resumeKey,
        pages: current.requestedPages,
        media: localFilter,
        models: [...localModels],
        layout: layoutIdentity(),
        selection: [...mounted].map(
          ([key, rendered]) => [key, rendered.artwork()] as const,
        ),
        viewport: captureViewport(),
      };
    };
    function pagination() {
      paging.replaceChildren();
      if (current.canPrepare) return;
      const next = current.more;
      if (!next) return;
      const replacePage = button("Next recommendations", () => void load(next));
      if (current.canAppend) {
        const addPage = button("Load more recommendations", async () => {
          cancelNotice(true);
          addPage.disabled = replacePage.disabled = true;
          const result = await read(
            `${endpoint}&append=true&cursor=${encodeURIComponent(next)}`,
          );
          if (!active() || !paging.isConnected) return;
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
          currentModelOptions();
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
    async function prepareRemaining() {
      const key = current.resumeKey;
      if (!active() || !current.canPrepare || !key) return;
      paging.replaceChildren(
        node("span", "Checking remaining recommendations…"),
      );
      const result = await read(
        `${endpoint}&prepare=${encodeURIComponent(key)}`,
      );
      if (!active()) return;
      if (["denied", "reconnect", "expired"].includes(result.state)) {
        closeUnverifiedFeed(result);
        return;
      }
      if (result.state !== "ready" || !result.items) {
        paging.replaceChildren(
          button("Retry remaining recommendations", prepareRemaining),
        );
        return;
      }
      for (const item of result.items)
        if (!items.has(item.artwork)) items.set(item.artwork, item);
      if (
        (current.reporting && !result.reporting) ||
        (current.submissions && !result.submissions)
      )
        activeSurfaces.forEach((dialog) => dialog.close());
      if (!result.submissions) contribution.replaceChildren();
      current = {
        ...current,
        canPrepare: false,
        canAppend: result.canAppend,
        submissions: result.submissions,
        reporting: result.reporting,
      };
      currentModelOptions();
      paint(true);
      pagination();
      readyToProbe = true;
      scheduleNotice();
    }
    pagination();
    if (state.submissions) contribution.append(form(state.quota?.limit));
    // Restore only after controls and contribution content contribute to the
    // document height. A pre-form scroll silently clamps short desktop decks.
    if (saved) restoreViewport(saved.viewport, match);
    if (current.canPrepare) void prepareRemaining();
    else {
      readyToProbe = true;
      scheduleNotice();
    }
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
    if (!section.isConnected) dispose();
  });
  function dispose() {
    if (lifetime.signal.aborted) return;
    ++generation;
    section.inert = true;
    cancelNotice();
    pageRead?.abort();
    lifetime.abort();
    disposeCards?.();
    watch.disconnect();
  }
  if (section.parentElement)
    watch.observe(section.parentElement, { childList: true });
  void load(null, "", reading);
  return { capture: () => capture?.(), dispose };
}
