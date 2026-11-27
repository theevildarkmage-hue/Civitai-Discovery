import { generatedCoverWasServed, localMedia } from "./artwork-media";
import { clearSeen, labelSeen } from "./viewing-observer";
import "./artwork-card.css";

export type Artwork = {
  id: number;
  creator: string;
  media_type: "image" | "video";
  hasMedia: boolean;
};
export type ArtistArtwork = Artwork & {
  works: number;
  reactions?: number;
  stats?: Record<string, number>;
  position?: number;
  seen?: boolean;
  seenArtwork?: boolean;
  indicator?: { label: string; reasons: string[] };
};
export type ArtworkDestination = "newer" | "older" | number;
export type ArtworkCarousel = {
  move: (
    destination: ArtworkDestination,
    isCurrent: () => boolean,
  ) => Promise<ArtistArtwork | null>;
};
export type CardDecoration = {
  followers?: number | null;
  stale?: boolean;
  avatar?: boolean;
  reactions?: string[];
  stats?: Record<string, number>;
};
export type ReactionUpdate = (
  artwork: number,
  state: readonly string[] | null,
) => void;
type CardOptions = {
  element?: "li" | "article";
  density?: "compact" | "portrait";
  subtitle?: string;
  avatar?: string;
  readDecoration?: (id: number) => Promise<CardDecoration | undefined>;
  openLabel?: string;
  accountActions?: (
    mount: HTMLElement,
    artwork: number,
    update: ReactionUpdate,
  ) => void;
  displaySeen?: "show" | "dim" | "hide";
  seenArtwork?: (id: number) => boolean;
  menu?: ReadonlyArray<{ label: string; run: (artwork: Artwork) => void }>;
  media?: (id: number, cover: boolean) => string | undefined;
  recoverCover?: (source: string) => string | undefined;
  navigate?: (
    id: number,
    destination: ArtworkDestination,
  ) => Promise<Partial<ArtistArtwork> & Artwork>;
  open: (
    artwork: ArtistArtwork,
    trigger: HTMLButtonElement,
    carousel?: ArtworkCarousel,
    update?: ReactionUpdate,
  ) => void;
};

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

export class ArtworkDeck {
  private active?: {
    stage: HTMLElement;
    player: HTMLVideoElement;
    button: HTMLButtonElement;
  };
  private readonly listeners = new AbortController();
  private readonly viewport = new IntersectionObserver((entries) => {
    if (
      entries.some(
        (entry) => entry.target === this.active?.stage && !entry.isIntersecting,
      )
    )
      this.stop();
  });
  private readonly lifetime = new MutationObserver(() => {
    if (!this.section.isConnected) this.dispose();
  });

  constructor(private readonly section: HTMLElement) {
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.stop();
      },
      { signal: this.listeners.signal },
    );
    window.addEventListener("discovery-content-change", () => this.stop(), {
      signal: this.listeners.signal,
    });
    const watch = () => {
      if (section.parentElement)
        this.lifetime.observe(section.parentElement, { childList: true });
      else this.dispose();
    };
    if (section.parentElement) watch();
    else queueMicrotask(watch);
  }

  play(
    stage: HTMLElement,
    preview: HTMLElement,
    button: HTMLButtonElement,
    source: string,
  ) {
    this.stop();
    const player = element("video");
    player.playsInline = true;
    player.preload = "none";
    player.muted = true;
    player.loop = true;
    player.src = source;
    this.active = { stage, player, button };
    preview.append(player);
    this.viewport.observe(stage);
    button.textContent = "Ⅱ";
    button.setAttribute("aria-label", "Pause video on card");
    const failed = () => {
      if (this.active?.player !== player) return;
      this.stop(stage);
      button.title = "Inline video unavailable. Open artwork for details.";
    };
    player.addEventListener("error", failed, { once: true });
    player.addEventListener("ended", () => this.stop(stage), { once: true });
    void player.play().catch(failed);
  }

  stop(stage?: HTMLElement): boolean {
    if (!this.active || (stage && this.active.stage !== stage)) return false;
    const { player, button } = this.active;
    this.active = undefined;
    this.viewport.disconnect();
    player.pause();
    player.removeAttribute("src");
    player.load();
    player.remove();
    button.textContent = "▶";
    button.setAttribute("aria-label", "Play video on card");
    return true;
  }

  dispose(): void {
    this.stop();
    this.lifetime.disconnect();
    this.listeners.abort();
  }
}

export function watchArtworkCovers(
  section: HTMLElement,
  sources: Map<HTMLElement, string>,
  recoverCover?: (source: string) => string | undefined,
): (() => void) & { add: (photos: ReadonlyMap<HTMLElement, string>) => void } {
  const visible = new Set<HTMLElement>();
  let active: HTMLImageElement | undefined;
  let disposed = false;

  function next(): void {
    if (disposed || active || section.closest("[hidden]")) return;
    for (const frame of visible) {
      visible.delete(frame);
      observer.unobserve(frame);
      const url = sources.get(frame);
      if (!url || !frame.isConnected) continue;
      sources.delete(frame);
      const image = element("img");
      image.alt = "";
      image.decoding = "async";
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
          if (failed && !disposed) {
            const enqueue = (source: string) => {
              if (disposed || !frame.isConnected) return;
              sources.set(frame, source);
              observer.observe(frame);
            };
            const recover = generatedCoverWasServed(url, requestedAt)
              ? localMedia(recoverCover?.(url))
              : undefined;
            if (recover) enqueue(recover);
            else
              frame.dispatchEvent(
                new CustomEvent("discovery-cover-failed", {
                  detail: () => enqueue(url),
                }),
              );
          }
          done();
        },
        { once: true },
      );
      frame.append(image);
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
  const followers = element("small");
  followers.hidden = true;
  byline.append(
    element("strong", card.creator),
    element("small", options.subtitle),
    followers,
  );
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
  const progress = element("div");
  progress.className = "artist-progress";
  progress.setAttribute("role", "group");
  progress.setAttribute("aria-label", "Artwork carousel positions");
  const footer = element("div");
  footer.className = "artist-footer";
  const position = element("span");
  const external = element("a", "Open on Civitai ↗");
  external.target = "_blank";
  external.rel = "noopener noreferrer";
  footer.append(position, external);
  let displayed = card;
  const observed = new Map<number, CardDecoration>();
  const direct = new Map<number, readonly string[] | null>();
  const updateReactions: ReactionUpdate = (id, state) => {
    direct.set(id, state);
    if (id === displayed.id) paintReactions();
  };
  const openCurrent = () => {
    deck.stop();
    closeAccountActions();
    options.open(
      displayed,
      action,
      card.works > 1 && options.navigate ? { move } : undefined,
      updateReactions,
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
  const play = deckButton("Play video on card", "▶", "artist-play", () => {
    if (deck.stop(stage)) return;
    const source = localMedia(options.media?.(displayed.id, false));
    if (!source) return;
    deck.play(stage, preview, play, source);
  });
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
  const markerCount = Math.min(card.works, 22);
  const markers = Array.from({ length: markerCount }, (_, i) => {
    const index =
      1 + Math.round((i * (card.works - 1)) / Math.max(1, markerCount - 1));
    return deckButton(
      `Show artwork ${index} of ${card.works}`,
      "",
      "artist-marker",
      () => void move(index),
    );
  });
  progress.append(...markers);
  const positionPicker = element("form");
  positionPicker.className = "artist-position-picker";
  positionPicker.hidden = !options.navigate || card.works <= markerCount;
  const positionLabel = element("label", "Artwork position");
  const positionInput = element("input");
  positionInput.type = "number";
  positionInput.min = "1";
  positionInput.max = String(card.works);
  positionInput.required = true;
  positionLabel.append(positionInput);
  const go = element("button", "Go");
  go.type = "submit";
  positionPicker.append(positionLabel, go);
  positionPicker.addEventListener("submit", (event) => {
    event.preventDefault();
    const index = positionInput.valueAsNumber;
    if (Number.isInteger(index) && index >= 1 && index <= card.works)
      void move(index);
  });
  let retryCover: (() => void) | undefined;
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
  function loadMovedPreview(src: string): void {
    const image = element("img");
    const artwork = displayed.id;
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
        if (!current) return;
        const recover = generatedCoverWasServed(src, requestedAt)
          ? localMedia(options.recoverCover?.(src))
          : undefined;
        if (recover) loadMovedPreview(recover);
        else offerRetry(() => loadMovedPreview(src));
      },
      { once: true },
    );
    preview.append(image);
    image.src = src;
  }
  let moving = false;
  function paint(initial = false) {
    clearCoverRetry();
    const evidence = displayed.id === card.id ? card.indicator : undefined;
    kind.toggleAttribute("data-recommendation", !!evidence);
    kind.textContent =
      evidence?.label ??
      (displayed.media_type === "video" ? "Video" : "Artwork");
    if (evidence) {
      const why = evidence.reasons.join(" · ");
      kind.title = why;
      action.setAttribute("aria-description", `${evidence.label}. ${why}`);
    } else {
      kind.removeAttribute("title");
      action.removeAttribute("aria-description");
    }
    play.hidden =
      displayed.media_type !== "video" || !displayed.hasMedia || !options.media;
    const index = displayed.position ?? 1;
    positionInput.value = String(index);
    const marker = Math.round(
      ((index - 1) / Math.max(1, card.works - 1)) * (markers.length - 1),
    );
    markers.forEach((part, i) => {
      part.classList.toggle("current", i === marker);
      if (
        i === marker &&
        part.getAttribute("aria-label") ===
          `Show artwork ${index} of ${card.works}`
      )
        part.setAttribute("aria-current", "true");
      else part.removeAttribute("aria-current");
    });
    position.textContent = `${index} of ${card.works} · ${displayed.media_type === "video" ? "video" : "image"}`;
    external.href = `https://civitai.com/images/${displayed.id}`;
    older.hidden = newer.hidden = !options.navigate || card.works < 2;
    progress.hidden = !options.navigate;
    if (card.works < 2) progress.setAttribute("aria-hidden", "true");
    if (card.works < 2)
      markers.forEach((part) => {
        part.disabled = true;
      });
    paintReactions();
    if (displayed.hasMedia && displayed.media_type === "image") {
      const src = localMedia(options.media?.(displayed.id, true));
      if (!src) return;
      if (initial) sources.set(preview, src);
      else loadMovedPreview(src);
    }
  }
  function paintReactions() {
    const read = observed.get(displayed.id);
    const active = direct.has(displayed.id)
      ? direct.get(displayed.id)
      : read?.reactions;
    breakdown.replaceChildren();
    for (const [key, symbol, label, reaction] of [
      ["likeCount", "👍", "Likes", "Like"],
      ["heartCount", "❤️", "Hearts", "Heart"],
      ["laughCount", "😆", "Laughs", "Laugh"],
      ["cryCount", "😢", "Cries", "Cry"],
    ] as const) {
      const count = read?.stats?.[key] ?? displayed.stats?.[key];
      const selected = active?.includes(reaction) === true;
      if (count === undefined && !selected) continue;
      const measure = element(
        "span",
        `${symbol}${count === undefined ? "" : ` ${count.toLocaleString()}`}`,
      );
      measure.setAttribute(
        "aria-label",
        `${label}${count === undefined ? "" : `: ${count}`}${selected ? ", reacted" : ""}`,
      );
      measure.classList.toggle("reaction-active", selected);
      breakdown.append(measure);
    }
  }
  async function move(
    destination: ArtworkDestination,
    isCurrent?: () => boolean,
  ): Promise<ArtistArtwork | null> {
    if (
      moving ||
      destination === displayed.position ||
      (isCurrent && !isCurrent())
    )
      return null;
    moving = true;
    closeAccountActions();
    error.textContent = "";
    try {
      if (!options.navigate) return null;
      const updated = await options.navigate(displayed.id, destination);
      if (!stage.isConnected || (isCurrent && !isCurrent())) return null;
      deck.stop(stage);
      sources.delete(preview);
      preview.replaceChildren();
      displayed = { ...card, ...updated };
      clearSeen(action);
      if (displayed.seenArtwork || options.seenArtwork?.(displayed.id))
        labelSeen(action, true);
      else if (displayed.seen) labelSeen(action);
      action.dispatchEvent(new Event("discovery-artwork-changed"));
      paint();
      const id = displayed.id;
      if (options.readDecoration && !observed.has(id) && !direct.has(id)) {
        void options
          .readDecoration(id)
          .then((input) => {
            if (!input || !cell.isConnected || direct.has(id)) return;
            observed.set(id, input);
            if (displayed.id === id) paintReactions();
          })
          .catch(() => undefined);
      }
      return displayed;
    } catch {
      if (!isCurrent && stage.isConnected)
        error.textContent = "Artwork is unavailable.";
      return null;
    } finally {
      moving = false;
    }
  }
  action.addEventListener("click", openCurrent);
  stage.append(action, older, newer, play, follow, error, retryPreview);
  if (options.menu?.length) {
    const menu = element("details");
    menu.className = "artist-menu";
    const toggle = element("summary", "⋯");
    toggle.setAttribute("aria-label", `More actions for ${card.creator}`);
    menu.append(toggle);
    for (const entry of options.menu)
      menu.append(
        deckButton(entry.label, entry.label, "artist-menu-item", () => {
          menu.open = false;
          entry.run(displayed);
        }),
      );
    stage.append(menu);
  }
  stats.append(breakdown, activity, info);
  cell.append(stage, progress, positionPicker, stats, inlineActions, footer);
  cell.dataset.seenDisplay = options.displaySeen ?? "show";
  if (card.seenArtwork || card.seen) labelSeen(action, !!card.seenArtwork);
  paint(true);
  function decorate(id: number, input: CardDecoration, avatarPath?: string) {
    if (!cell.isConnected || id !== card.id) return;
    if (!direct.has(id)) observed.set(id, input);
    if (typeof input.followers === "number") {
      followers.textContent = `${input.followers.toLocaleString()} followers${input.stale ? " (cached)" : ""}`;
      followers.hidden = false;
    }
    if (id === displayed.id) paintReactions();
    const source = localMedia(avatarPath);
    return source ? { frame: avatar, source } : undefined;
  }
  return {
    element: cell,
    trigger: action,
    artwork: () => displayed.id,
    decorate,
  };
}
