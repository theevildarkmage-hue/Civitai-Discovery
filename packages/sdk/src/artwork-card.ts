import { ArtworkVideoDeck as ArtworkDeck } from "./artwork-video-deck";
import {
  paintArtworkReactions,
  type ArtworkReaction,
  type ArtworkReactionCommand,
} from "./artwork-reactions";
import {
  creatorFollowControl,
  type CreatorFollowAction,
  type FollowProjection,
} from "./creator-follow";
import { retryAccountRead } from "./action-recovery";
import {
  renderArtworkAttribution,
  type ArtworkAttribution,
} from "./artwork-attribution";
export { ArtworkDeck };
import {
  generatedCoverWasServed,
  localMedia,
  mediaWasConfirmedMissing,
  pacedCoverDelay,
} from "./artwork-media";
import { clearSeen, labelSeen } from "./viewing-observer";
import { artworkChevron } from "./artwork-icons";
import "./artwork-card.css";

export type Artwork = {
  id: number;
  creator: string;
  media_type: "image" | "video";
  hasMedia: boolean;
  createdDay?: string | null;
};
export type ArtistArtwork = Artwork & {
  works: number;
  reactions?: number;
  stats?: Record<string, number>;
  position?: number;
  seen?: boolean;
  seenArtwork?: boolean;
  indicator?: { label: string; reasons: string[] };
  frequentReactions?: number;
};
export type ArtworkDestination = "newer" | "older" | number;
export type ArtworkSelection =
  (Partial<ArtistArtwork> & Artwork) | { exhausted: true };
export type ArtworkExclusion = { remove: () => void; focus: () => void };
export type ArtworkCarousel = {
  move: (
    destination: ArtworkDestination,
    isCurrent: () => boolean,
  ) => Promise<ArtistArtwork | null>;
  onMissing: (listener: () => void) => () => void;
  reportMissing: (artwork: number) => void;
  exclusion: (artwork: number) => ArtworkExclusion;
  connected: () => boolean;
  focusReplacement: () => void;
};
export type CardDecoration = {
  followers?: number | null;
  emerging?: boolean;
  stale?: boolean;
  avatar?: boolean;
  reactions?: string[];
  stats?: Record<string, number>;
  follow?: FollowProjection;
};
export type ReactionUpdate = (
  artwork: number,
  state: readonly string[] | null,
  stats?: Readonly<Record<string, number>>,
) => void;
export type ArtworkReactionAction = (
  artwork: number,
  ...command: ArtworkReactionCommand
) => Promise<{
  reactions: readonly string[];
  stats?: Readonly<Record<string, number>>;
}>;
export type ArtworkMenuItem = {
  label: string;
  run: (artwork: Artwork, trigger: HTMLElement, host: HTMLElement) => void;
};
type CardOptions = {
  element?: "li" | "article";
  density?: "compact" | "portrait";
  presentation?: "auto";
  autoPlay?: boolean;
  subtitle?: string | ((artwork: ArtistArtwork) => string | undefined);
  attribution?: (artwork: ArtistArtwork) => ArtworkAttribution | undefined;
  archiveDay?: string;
  avatar?: string;
  readDecoration?: (id: number) => Promise<CardDecoration | undefined>;
  react?: ArtworkReactionAction;
  follow?: CreatorFollowAction;
  followCreator?: number;
  openLabel?: string;
  accountActions?: (
    mount: HTMLElement,
    artwork: number,
    update: ReactionUpdate,
  ) => void;
  displaySeen?: "show" | "dim" | "hide";
  seenArtwork?: (id: number) => boolean;
  menu?: ReadonlyArray<ArtworkMenuItem>;
  media?: (id: number, cover: boolean) => string | undefined;
  recoverCover?: (source: string) => string | undefined;
  poster?: (artwork: number) => string | undefined;
  removed?: (artwork: ArtistArtwork, reason: "missing" | "filtered") => void;
  markUnavailable?: (artwork: number) => void;
  focusFallback?: HTMLElement;
  navigate?: (
    id: number,
    destination: ArtworkDestination,
  ) => Promise<ArtworkSelection>;
  reproject?: (creator: string, position: number) => Promise<ArtworkSelection>;
  open: (
    artwork: ArtistArtwork,
    trigger: HTMLButtonElement,
    carousel?: ArtworkCarousel,
    update?: ReactionUpdate,
    unavailable?: () => void,
    exclusion?: ArtworkExclusion,
  ) => void;
};

const cardDate = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function deckButton(
  label: string,
  text: string,
  style: string,
  click: () => void,
) {
  const control = element("button", text);
  control.type = "button";
  control.className = style;
  control.setAttribute("aria-label", label);
  control.addEventListener("click", click);
  return control;
}

export function watchArtworkCovers(
  section: HTMLElement,
  sources: Map<HTMLElement, string>,
  recoverCover?: (source: string) => string | undefined,
): (() => void) & { add: (photos: ReadonlyMap<HTMLElement, string>) => void } {
  const visible = new Set<HTMLElement>();
  const deferred = new WeakMap<HTMLElement, string>();
  let active: HTMLImageElement | undefined;
  let pacedFrame: HTMLElement | undefined;
  let paused: number | undefined;
  let disposed = false;

  function next(): void {
    if (
      disposed ||
      active ||
      paused !== undefined ||
      section.closest("[hidden]")
    )
      return;
    // A paced frame must get the next available slot before new arrivals.
    const preferred =
      pacedFrame && visible.has(pacedFrame) ? pacedFrame : undefined;
    pacedFrame = undefined;
    for (const frame of preferred ? [preferred, ...visible] : visible) {
      visible.delete(frame);
      observer.unobserve(frame);
      const url = sources.get(frame);
      if (!url || !frame.isConnected) continue;
      sources.delete(frame);
      const image = element("img");
      image.alt = "";
      image.decoding = "async";
      const optional = frame.hasAttribute("data-optional-poster");
      const requestedAt = performance.now();
      active = image;
      function done(): void {
        active = undefined;
        next();
      }
      image.addEventListener(
        "load",
        () => {
          image.dataset.loaded = "true";
          if (image.isConnected)
            frame.dispatchEvent(new Event("discovery-cover-loaded"));
          done();
        },
        { once: true },
      );
      image.addEventListener(
        "error",
        () => {
          const failed = image.isConnected;
          image.remove();
          if (failed && !disposed && !optional) {
            const enqueue = (source: string) => {
              if (disposed || !frame.isConnected) return;
              sources.set(frame, source);
              observer.observe(frame);
            };
            const recover = generatedCoverWasServed(url, requestedAt)
              ? localMedia(recoverCover?.(url))
              : undefined;
            const delay = pacedCoverDelay(url, requestedAt);
            if (delay !== undefined) {
              paused = window.setTimeout(() => {
                paused = undefined;
                next();
              }, delay);
            }
            if (delay !== undefined && deferred.get(frame) !== url) {
              deferred.set(frame, url);
              pacedFrame = frame;
              enqueue(url);
            } else if (recover) enqueue(recover);
            else if (mediaWasConfirmedMissing(url, requestedAt))
              frame.dispatchEvent(new Event("discovery-cover-missing"));
            else
              frame.dispatchEvent(
                new CustomEvent("discovery-cover-failed", {
                  detail: () => {
                    deferred.delete(frame);
                    enqueue(url);
                  },
                }),
              );
          }
          done();
        },
        { once: true },
      );
      frame.prepend(image);
      image.src = url;
      break;
    }
  }

  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const frame = entry.target as HTMLElement;
      if (entry.isIntersecting) visible.add(frame);
      else visible.delete(frame);
    }
    next();
  });
  for (const frame of sources.keys()) observer.observe(frame);

  const parent = section.parentElement;
  const lifecycle = new MutationObserver(() => {
    if (!section.isConnected) dispose();
  });
  if (parent) lifecycle.observe(parent, { childList: true });

  function dispose(): void {
    disposed = true;
    observer.disconnect();
    lifecycle.disconnect();
    window.clearTimeout(paused);
    active?.removeAttribute("src");
    visible.clear();
    sources.clear();
  }

  return Object.assign(dispose, {
    add(photos: ReadonlyMap<HTMLElement, string>) {
      if (disposed) return;
      for (const [frame, url] of photos) {
        sources.set(frame, url);
        observer.observe(frame);
      }
    },
  });
}

export function renderArtworkCard(
  card: ArtistArtwork,
  options: CardOptions,
  deck: ArtworkDeck,
  sources: Map<HTMLElement, string>,
) {
  const cell = element(options.element ?? "article");
  cell.dataset.sdkComponent = "artwork-card";
  cell.dataset.presentation = options.navigate ? "creator" : "artwork";
  cell.dataset.density = options.density ?? "portrait";
  cell.className = "artist-card";
  const stage = element("div");
  stage.className = "artist-stage";
  const action = element("button");
  action.type = "button";
  action.className = "gallery-card";
  action.setAttribute(
    "aria-label",
    options.openLabel ?? `Open artwork by ${card.creator}`,
  );
  const preview = element("span");
  preview.className = "artist-preview";
  preview.setAttribute("aria-hidden", "true");
  const kind = element("span");
  kind.className = "artist-kind";
  const title = element("span");
  title.className = "artist-identity";
  const avatar = element(
    "span",
    Array.from(card.creator.trim())[0]?.toUpperCase() ?? "?",
  );
  avatar.className = "artist-initial";
  avatar.setAttribute("aria-hidden", "true");
  const byline = element("span");
  const dateLine = element("small");
  const date = element("time");
  dateLine.append(date);
  const followerLine = element("span");
  followerLine.className = "artist-follower-line";
  followerLine.hidden = true;
  const followers = element("small");
  const compact = options.density === "compact";
  const emerging = element("small", compact ? "✦" : "Emerging");
  emerging.className = "artist-emerging";
  emerging.setAttribute("aria-label", "Emerging creator");
  emerging.hidden = true;
  followerLine.append(followers, emerging);
  const subtitle = element("small");
  const creatorName = element("strong", card.creator);
  const nameLine = element("span");
  nameLine.className = "artist-name-line";
  const familiarity = element("span", "\u2665");
  familiarity.className = "artist-familiarity";
  familiarity.setAttribute("aria-hidden", "true");
  familiarity.hidden = true;
  nameLine.append(creatorName, familiarity);
  byline.append(nameLine, dateLine, subtitle, followerLine);
  if (options.avatar) {
    const picture = element("img");
    const source = localMedia(options.avatar);
    if (source) {
      picture.alt = "";
      picture.addEventListener("error", () => picture.remove(), { once: true });
      picture.src = source;
      avatar.append(picture);
    }
  }
  title.append(avatar, byline);
  action.append(preview, kind, title);
  const activity = element(
    "span",
    card.reactions === undefined
      ? ""
      : `${card.reactions.toLocaleString()} reactions · ${card.works} ${card.works === 1 ? "work" : "works"}`,
  );
  activity.className = "gallery-activity";
  activity.hidden = card.reactions === undefined;
  const stats = element("div");
  stats.className = "artist-stats";
  const breakdown = element("div");
  breakdown.className = "artist-reactions";
  const reactionStatus = element("p");
  reactionStatus.className = "artist-reaction-status";
  reactionStatus.hidden = true;
  reactionStatus.setAttribute("role", "status");
  const progress = element("div");
  progress.className = "artist-progress";
  progress.setAttribute("role", "group");
  progress.setAttribute("aria-label", "Artwork carousel positions");
  const footer = element("div");
  footer.className = "artist-footer";
  const attribution = element("small");
  attribution.className = "artist-attribution";
  attribution.hidden = true;
  const position = element("span");
  const external = element("a", "Open on Civitai ↗");
  external.target = "_blank";
  external.rel = "noopener noreferrer";
  footer.append(position, external);
  let displayed = card;
  let selectionEpoch = 0;
  let following: boolean | null | undefined;
  const askFollow = options.follow;
  const primaryFollow = askFollow
    ? creatorFollowControl(
        deck,
        card.creator,
        (desired) => askFollow(displayed.id, desired),
        (message) => {
          reactionStatus.hidden = false;
          reactionStatus.textContent = message;
        },
        (confirmed) => {
          following = confirmed;
          paintEvidence();
        },
        () => selectionEpoch,
      )
    : undefined;
  let whenMissing: (() => void) | undefined;
  const carousel: ArtworkCarousel = {
    move,
    reportMissing,
    exclusion: exclusionFor,
    connected: () => cell.isConnected,
    focusReplacement: () => replacement?.focus(),
    onMissing(listener) {
      whenMissing = listener;
      return () => {
        if (whenMissing === listener) whenMissing = undefined;
      };
    },
  };
  const observed = new Map<number, CardDecoration>();
  const direct = new Map<number, readonly string[] | null>();
  const confirmedCounts = new Map<number, Readonly<Record<string, number>>>();
  const pendingReactions = new Set<number>();
  const updateReactions: ReactionUpdate = (id, state, totals) => {
    direct.set(id, state);
    if (totals) confirmedCounts.set(id, totals);
    if (id === displayed.id) paintReactions();
  };
  const openCurrent = () => {
    if (filtering) return;
    deck.stop();
    closeAccountActions();
    const opened = displayed.id;
    options.open(
      displayed,
      action,
      options.navigate ? carousel : undefined,
      updateReactions,
      () => reportMissing(opened),
      exclusionFor(opened),
    );
  };
  const info = deckButton(
    "Artwork details",
    "ⓘ",
    "artist-details",
    openCurrent,
  );
  const older = deckButton(
    "Browse older artwork",
    "‹",
    "artist-prev",
    () => void move("older"),
  );
  const newer = deckButton(
    "Browse newer artwork",
    "›",
    "artist-next",
    () => void move("newer"),
  );
  older.replaceChildren(artworkChevron("left"));
  newer.replaceChildren(artworkChevron("right"));
  const play = deckButton("Play video on card", "▶", "artist-play", () => {
    const video = videoSource();
    if (video) deck.toggle(video);
  });
  function videoSource() {
    if (displayed.media_type !== "video" || !displayed.hasMedia)
      return undefined;
    const source = localMedia(options.media?.(displayed.id, false));
    if (!source) return undefined;
    const id = displayed.id;
    return {
      stage,
      preview,
      button: play,
      source,
      unavailable: () => reportMissing(id),
    };
  }
  const error = element("span");
  error.className = "artist-error";
  error.setAttribute("role", "status");
  const inlineActions = element("div");
  inlineActions.className = "artist-inline-actions";
  inlineActions.hidden = true;
  const follow = deckButton(
    "Follow or react",
    "Account actions",
    "artist-account",
    () => {
      if (!inlineActions.hidden) {
        closeAccountActions(true);
        return;
      }
      inlineActions.hidden = false;
      follow.setAttribute("aria-expanded", "true");
      options.accountActions?.(inlineActions, displayed.id, updateReactions);
    },
  );
  follow.hidden = !options.accountActions;
  follow.setAttribute("aria-expanded", "false");
  function closeAccountActions(focus = false): void {
    inlineActions.hidden = true;
    inlineActions.replaceChildren();
    follow.setAttribute("aria-expanded", "false");
    if (focus) follow.focus();
  }
  inlineActions.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.stopPropagation();
      closeAccountActions(true);
    }
  });
  let markers: HTMLButtonElement[] = [];
  let markerWorks = 0;
  const touchTargets =
    navigator.maxTouchPoints > 0 ||
    window.matchMedia("(any-pointer: coarse)").matches;
  if (touchTargets) progress.setAttribute("data-touch-targets", "");
  const markerLimit = touchTargets ? 6 : 22;
  const positionPicker = element("form");
  positionPicker.className = "artist-position-picker";
  const positionLabel = element("label", "Artwork position");
  const positionInput = element("input");
  positionInput.type = "number";
  positionInput.min = "1";
  positionInput.required = true;
  positionLabel.append(positionInput);
  const go = element("button", "Go");
  go.type = "submit";
  positionPicker.append(positionLabel, go);
  positionPicker.addEventListener("submit", (event) => {
    event.preventDefault();
    const index = positionInput.valueAsNumber;
    if (Number.isInteger(index) && index >= 1 && index <= displayed.works)
      void move(index);
  });
  let retryCover: (() => void) | undefined;
  let pacedCoverTimer: number | undefined;
  const retryPreview = deckButton(
    "Retry preview",
    "Retry preview",
    "artist-cover-retry",
    () => {
      const again = retryCover;
      if (!again) return;
      retryCover = undefined;
      retryPreview.setAttribute("aria-disabled", "true");
      retryPreview.setAttribute("aria-label", "Retrying preview");
      retryPreview.textContent = "Retrying preview…";
      again();
    },
  );
  retryPreview.hidden = true;
  function offerRetry(again: () => void): void {
    retryCover = again;
    retryPreview.textContent = "Preview unavailable. Retry";
    retryPreview.setAttribute("aria-label", "Retry preview");
    retryPreview.removeAttribute("aria-disabled");
    retryPreview.hidden = false;
  }
  function clearCoverRetry(restore = false): void {
    window.clearTimeout(pacedCoverTimer);
    pacedCoverTimer = undefined;
    if (restore && document.activeElement === retryPreview) action.focus();
    retryCover = undefined;
    retryPreview.hidden = true;
  }
  preview.addEventListener("discovery-cover-failed", (event) => {
    if (event instanceof CustomEvent && typeof event.detail === "function")
      offerRetry(event.detail);
  });
  preview.addEventListener("discovery-cover-loaded", () =>
    clearCoverRetry(true),
  );
  preview.addEventListener("discovery-cover-missing", () =>
    reportMissing(displayed.id),
  );
  function loadMovedPreview(
    src: string,
    optional = false,
    paced = false,
  ): void {
    const image = element("img");
    const artwork = displayed.id;
    const scope = scopeRevision;
    const selection = selectionEpoch;
    const requestedAt = performance.now();
    image.alt = "";
    image.addEventListener(
      "load",
      () => {
        if (!image.isConnected || displayed.id !== artwork) return;
        image.dataset.loaded = "true";
        clearCoverRetry(true);
      },
      { once: true },
    );
    image.addEventListener(
      "error",
      () => {
        const current = image.isConnected && displayed.id === artwork;
        image.remove();
        if (!current || optional) return;
        const delay = pacedCoverDelay(src, requestedAt);
        if (delay !== undefined && !paced) {
          // The moved photo shares the same admission budget as initial covers.
          pacedCoverTimer = window.setTimeout(() => {
            pacedCoverTimer = undefined;
            if (
              !cell.isConnected ||
              scope !== scopeRevision ||
              selection !== selectionEpoch
            )
              return;
            if (cell.closest("[hidden]"))
              offerRetry(() => loadMovedPreview(src));
            else loadMovedPreview(src, false, true);
          }, delay);
          return;
        }
        const recover = generatedCoverWasServed(src, requestedAt)
          ? localMedia(options.recoverCover?.(src))
          : undefined;
        if (recover) loadMovedPreview(recover);
        else if (mediaWasConfirmedMissing(src, requestedAt))
          reportMissing(artwork);
        else offerRetry(() => loadMovedPreview(src));
      },
      { once: true },
    );
    preview.prepend(image);
    image.src = src;
  }
  let moving = false;
  let lastDirection: "older" | "newer" = "older";
  let missingArtwork: number | undefined;
  let missingWhileMoving = false;
  let replacement: HTMLElement | undefined;
  let filtering = false;
  let restoreFocusOnFilter = false;
  let scopeRevision = 0;

  function disposeCard(): void {
    ++scopeRevision;
    clearCoverRetry();
    closeAccountActions();
    deck.offer(stage);
    sources.delete(preview);
    preview
      .querySelectorAll("img")
      .forEach((image) => image.removeAttribute("src"));
    cell.remove();
  }

  function removeCard(reason: "missing" | "filtered" = "missing"): void {
    const focus = cell.contains(document.activeElement);
    const neighboring = (
      cell.nextElementSibling ?? cell.previousElementSibling
    )?.querySelector<HTMLButtonElement>(".gallery-card");
    replacement = neighboring ?? options.focusFallback;
    disposeCard();
    if (focus) replacement?.focus();
    options.removed?.(displayed, reason);
  }

  function exclusionFor(artwork: number): ArtworkExclusion {
    return {
      remove: () => {
        if (!filtering && cell.isConnected && displayed.id === artwork)
          void excludeCurrent(artwork);
      },
      focus: () => {
        if (filtering) restoreFocusOnFilter = true;
        else if (action.isConnected) action.focus();
        else replacement?.focus();
      },
    };
  }

  async function excludeCurrent(artwork: number): Promise<void> {
    filtering = true;
    ++scopeRevision;
    cell.inert = true;
    cell.setAttribute("aria-busy", "true");
    closeAccountActions();
    deck.offer(stage);
    sources.delete(preview);
    preview.replaceChildren();
    reactionStatus.hidden = true;
    external.removeAttribute("href");
    clearCoverRetry();
    try {
      const updated = await options.reproject?.(
        card.creator,
        displayed.position ?? 1,
      );
      if (!cell.isConnected) return;
      if (!updated || "exhausted" in updated || updated.id === artwork) {
        removeCard("filtered");
        return;
      }
      selectArtwork(updated);
    } catch {
      if (cell.isConnected) removeCard("filtered");
    } finally {
      filtering = false;
      cell.inert = false;
      cell.removeAttribute("aria-busy");
      if (restoreFocusOnFilter && document.activeElement === document.body)
        exclusionFor(artwork).focus();
      restoreFocusOnFilter = false;
    }
  }

  function reportMissing(id: number): void {
    if (
      filtering ||
      displayed.id !== id ||
      !cell.isConnected ||
      cell.closest("[hidden]")
    )
      return;
    if (missingArtwork === id) return;
    missingArtwork = id;
    options.markUnavailable?.(id);
    if (moving) missingWhileMoving = true;
    else skipMissing();
  }

  function skipMissing(): void {
    if (missingArtwork !== displayed.id || !cell.isConnected) return;
    if (whenMissing) whenMissing();
    else if (options.navigate) void move(lastDirection);
    else removeCard();
  }

  function setSubtitle(text: string) {
    subtitle.textContent = text;
    subtitle.hidden = !text;
  }

  function paintEvidence(): void {
    const evidence = displayed.id === card.id ? card.indicator : undefined;
    const why = evidence?.reasons.join(" \u00b7 ");
    kind.toggleAttribute("data-recommendation", !!evidence);
    kind.textContent =
      evidence?.label ??
      (displayed.media_type === "video" ? "Video" : "Artwork");
    if (why) kind.title = why;
    else kind.removeAttribute("title");
    const count = card.frequentReactions;
    const hint =
      Number.isSafeInteger(count) &&
      count !== undefined &&
      count >= 5 &&
      (following === undefined || following === false)
        ? `You have reacted to ${count.toLocaleString()} of this artist's works and do not follow them.`
        : "";
    familiarity.hidden = !hint;
    familiarity.title = hint;
    const description = [evidence && `${evidence.label}. ${why ?? ""}`, hint]
      .filter(Boolean)
      .join(" ");
    if (description) action.setAttribute("aria-description", description);
    else action.removeAttribute("aria-description");
  }

  function paint(initial = false) {
    clearCoverRetry();
    const day = options.archiveDay ?? displayed.createdDay;
    const dateValue =
      day && /^\d{4}-\d{2}-\d{2}$/.test(day)
        ? new Date(`${day}T00:00:00Z`)
        : undefined;
    dateLine.hidden = !dateValue || !Number.isFinite(dateValue.valueOf());
    date.dateTime = dateLine.hidden ? "" : (day ?? "");
    date.textContent =
      !dateLine.hidden && dateValue ? cardDate.format(dateValue) : "";
    setSubtitle(
      (typeof options.subtitle === "function"
        ? options.subtitle(displayed)
        : options.subtitle) ?? "",
    );
    if (options.attribution)
      renderArtworkAttribution(attribution, options.attribution(displayed));
    paintEvidence();
    play.hidden =
      displayed.media_type !== "video" || !displayed.hasMedia || !options.media;
    const video = videoSource();
    deck.offer(stage, options.autoPlay ? video : undefined);
    const poster = video && localMedia(options.poster?.(displayed.id));
    preview.toggleAttribute("data-optional-poster", !!poster);
    paintPositions();
    paintReactions();
    if (poster || (displayed.hasMedia && displayed.media_type === "image")) {
      const src = poster ?? localMedia(options.media?.(displayed.id, true));
      if (!src) return;
      if (initial) sources.set(preview, src);
      else loadMovedPreview(src, !!poster);
    }
  }

  function paintPositions(): void {
    const index = displayed.position ?? 1;
    const works = displayed.works;
    if (options.presentation === "auto")
      cell.dataset.presentation = works > 1 ? "creator" : "artwork";
    if (markerWorks !== works) {
      markerWorks = works;
      const count = Math.min(works, markerLimit);
      markers = Array.from({ length: count }, (_, i) => {
        const index =
          1 + Math.round((i * (works - 1)) / Math.max(1, count - 1));
        return deckButton(
          `Show artwork ${index} of ${works}`,
          "",
          "artist-marker",
          () => void move(index),
        );
      });
      progress.replaceChildren(...markers);
      positionInput.max = String(works);
      positionPicker.hidden = !options.navigate || works <= count;
    }
    positionInput.value = String(index);
    const marker = Math.round(
      ((index - 1) / Math.max(1, works - 1)) * (markers.length - 1),
    );
    markers.forEach((part, i) => {
      part.classList.toggle("current", i === marker);
      if (
        i === marker &&
        part.getAttribute("aria-label") === `Show artwork ${index} of ${works}`
      )
        part.setAttribute("aria-current", "true");
      else part.removeAttribute("aria-current");
    });
    position.textContent = `${index} of ${works} · ${displayed.media_type === "video" ? "video" : "image"}`;
    external.href = `https://civitai.com/images/${displayed.id}`;
    older.hidden = newer.hidden = !options.navigate || works < 2;
    progress.hidden = !options.navigate;
    if (works < 2) progress.setAttribute("aria-hidden", "true");
    else progress.removeAttribute("aria-hidden");
    if (works < 2)
      markers.forEach((part) => {
        part.disabled = true;
      });
    if (displayed.reactions !== undefined)
      activity.textContent = `${displayed.reactions.toLocaleString()} reactions · ${works} ${works === 1 ? "work" : "works"}`;
  }
  function paintReactions(focus?: ArtworkReaction) {
    const read = observed.get(displayed.id);
    const active = direct.has(displayed.id)
      ? direct.get(displayed.id)
      : read?.reactions;
    paintArtworkReactions(
      breakdown,
      {
        reactions: active,
        stats: {
          ...displayed.stats,
          ...read?.stats,
          ...confirmedCounts.get(displayed.id),
        },
      },
      options.react
        ? (reaction, desired) => void react(reaction, desired)
        : undefined,
      moving || pendingReactions.has(displayed.id),
      focus,
    );
  }

  async function react(...command: ArtworkReactionCommand): Promise<void> {
    const artwork = displayed.id;
    const action = options.react;
    if (!action || pendingReactions.has(artwork) || moving) return;
    const revision = scopeRevision;
    const selection = selectionEpoch;
    const active = () =>
      cell.isConnected &&
      selectionEpoch === selection &&
      scopeRevision === revision &&
      !moving;
    const trigger = document.activeElement;
    let reload: HTMLButtonElement | undefined;
    pendingReactions.add(artwork);
    closeAccountActions();
    reactionStatus.hidden = false;
    reactionStatus.textContent = command.length
      ? "Saving reaction to Civitai."
      : "Reading Civitai reaction state.";
    paintReactions();
    try {
      let confirmed: Awaited<ReturnType<ArtworkReactionAction>> | undefined;
      let recovered = false;
      try {
        confirmed = await action(artwork, ...command);
      } catch (error) {
        if (!active()) return;
        confirmed = await retryAccountRead(
          error,
          active,
          () => action(artwork),
          (message) => {
            updateReactions(artwork, null);
            reactionStatus.textContent = message;
          },
        );
        recovered = true;
      }
      if (!confirmed) return;
      if (!cell.isConnected) return;
      confirmedCounts.delete(artwork);
      updateReactions(artwork, confirmed.reactions, confirmed.stats);
      if (displayed.id === artwork)
        reactionStatus.textContent =
          (recovered
            ? "Reaction state refreshed. No change was retried."
            : command.length
              ? "Reaction confirmed."
              : "Reaction state refreshed.") +
          (confirmed.stats ? "" : " Totals could not be refreshed.");
    } catch {
      if (!cell.isConnected) return;
      updateReactions(artwork, null);
      if (displayed.id === artwork) {
        reactionStatus.textContent = command.length
          ? "Could not confirm the reaction."
          : "Could not read Civitai reaction state.";
        reload = deckButton(
          "Reload reaction state",
          "Reload reaction state",
          "artist-reaction-reload",
          () => void react(),
        );
        reactionStatus.append(reload);
      }
    } finally {
      pendingReactions.delete(artwork);
      if (cell.isConnected && displayed.id === artwork) {
        const ownsFocus =
          document.activeElement === document.body ||
          document.activeElement === trigger;
        paintReactions(
          ownsFocus && !reload ? (command[0] ?? "Like") : undefined,
        );
        if (ownsFocus) reload?.focus();
      }
    }
  }
  async function move(
    destination: ArtworkDestination,
    isCurrent?: () => boolean,
  ): Promise<ArtistArtwork | null> {
    if (
      moving ||
      filtering ||
      destination === displayed.position ||
      (isCurrent && !isCurrent())
    )
      return null;
    moving = true;
    const revision = scopeRevision;
    reactionStatus.hidden = true;
    paintReactions();
    closeAccountActions();
    error.textContent = "";
    try {
      if (!options.navigate) return null;
      if (typeof destination === "string") lastDirection = destination;
      const updated = await options.navigate(displayed.id, destination);
      if (
        revision !== scopeRevision ||
        !stage.isConnected ||
        stage.closest("[hidden]") ||
        (isCurrent && !isCurrent())
      )
        return null;
      if ("exhausted" in updated) {
        removeCard();
        return null;
      }
      selectArtwork(updated);
      return displayed;
    } catch {
      if (scopeRevision === revision && !isCurrent && stage.isConnected) {
        error.textContent = "Artwork is unavailable.";
        if (missingArtwork === displayed.id)
          offerRetry(() => void move(lastDirection));
      }
      return null;
    } finally {
      moving = false;
      if (cell.isConnected) paintReactions();
      if (missingWhileMoving) {
        missingWhileMoving = false;
        queueMicrotask(skipMissing);
      }
    }
  }
  function selectArtwork(updated: Partial<ArtistArtwork> & Artwork): void {
    deck.stop(stage);
    sources.delete(preview);
    preview.replaceChildren();
    ++selectionEpoch;
    displayed = { ...card, seenArtwork: undefined, ...updated };
    if (missingArtwork !== displayed.id) missingArtwork = undefined;
    clearSeen(action);
    if (displayed.seenArtwork || options.seenArtwork?.(displayed.id))
      labelSeen(action, true, !!displayed.seen);
    else if (displayed.seen) labelSeen(action, false, true);
    action.dispatchEvent(new Event("discovery-artwork-changed"));
    paint();
    const id = displayed.id;
    if (options.readDecoration && !observed.has(id) && !direct.has(id)) {
      void options
        .readDecoration(id)
        .then((input) => {
          if (!input || !cell.isConnected || direct.has(id)) return;
          observed.set(id, input);
          if (displayed.id === id && !filtering) {
            paintReactions();
            if (input.follow) primaryFollow?.bind(input.follow);
          }
        })
        .catch(() => undefined);
    }
  }
  action.addEventListener("click", openCurrent);
  stage.append(action, older, newer, play, follow, error, retryPreview);
  if (primaryFollow) stage.append(primaryFollow.button);
  cell.append(stage, progress, positionPicker, stats, inlineActions);
  if (options.attribution) cell.append(attribution);
  cell.append(footer);
  if (options.menu?.length) {
    cell.setAttribute("data-artwork-menu", "");
    const menu = element("details");
    menu.className = "artist-menu";
    menu.setAttribute("name", "discovery-artist-actions");
    const toggle = element("summary", "⋯");
    toggle.setAttribute("aria-label", `More actions for ${card.creator}`);
    menu.append(toggle);
    menu.addEventListener("keydown", (event) => {
      if (event.key !== "Escape" || !menu.open) return;
      event.stopPropagation();
      menu.open = false;
      toggle.focus();
    });
    for (const entry of options.menu)
      menu.append(
        deckButton(entry.label, entry.label, "artist-menu-item", () => {
          menu.open = false;
          entry.run(displayed, toggle, cell);
        }),
      );
    cell.append(menu);
  }
  stats.append(breakdown, reactionStatus, activity, info);
  cell.dataset.seenDisplay = options.displaySeen ?? "show";
  if (options.followCreator !== undefined)
    primaryFollow?.bind({ creator: options.followCreator, following: null });
  if (card.seenArtwork || card.seen)
    labelSeen(action, !!card.seenArtwork, !!card.seen);
  paint(true);
  function decorate(id: number, input: CardDecoration, avatarPath?: string) {
    if (!cell.isConnected || id !== card.id) return;
    if (!direct.has(id)) observed.set(id, input);
    if (typeof input.followers === "number") {
      followers.textContent = `${input.followers.toLocaleString()} followers${input.stale ? " (cached)" : ""}`;
      followerLine.hidden = false;
    }
    if (input.followers !== undefined) {
      emerging.hidden = input.emerging !== true;
      emerging.title = input.stale
        ? "Fewer than 1,000 followers at the last observation."
        : "Fewer than 1,000 followers";
    }
    if (id === displayed.id) paintReactions();
    if (input.follow) primaryFollow?.bind(input.follow);
    else primaryFollow?.settleUnconfirmed();
    const source = localMedia(avatarPath);
    return source ? { frame: avatar, source } : undefined;
  }
  return {
    element: cell,
    trigger: action,
    artwork: () => displayed.id,
    dispose: disposeCard,
    setSubtitle,
    updateWorks: (works: number) => {
      if (
        !Number.isSafeInteger(works) ||
        works < (displayed.position ?? 1) ||
        filtering
      )
        return;
      displayed = { ...displayed, works };
      paintPositions();
    },
    decorate,
  };
}
