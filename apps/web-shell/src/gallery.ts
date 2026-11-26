import { labelSeen, watchSeen } from "./gallery-seen";

export type PersonalView = "followed" | "new" | "for-you" | "emerging";
type View = "popular" | PersonalView;

type PersonalStatus = {
  state: "missing" | "ready" | "stale";
  refreshing: boolean;
  failed: boolean;
  retryAfter: number;
  generation: string | null;
};

type GateStatus = {
  needsTags?: boolean;
  running: "import" | "tags" | null;
  failed: boolean;
  queued?: boolean;
  generation: string | null;
};

type RecommendationStatus = {
  generation: string | null;
  ready: boolean;
  refreshing: boolean;
  busy: boolean;
  failed: boolean;
  partial: boolean;
};

function isRecommendation(view: View): boolean {
  return view === "for-you" || view === "emerging";
}

const viewLabels: Record<View, string> = {
  popular: "Popular",
  followed: "Followed First",
  new: "New to You",
  "for-you": "For You",
  emerging: "Emerging",
};

type Segment = "all" | "morning" | "evening";

export type GalleryWindow = {
  day: string;
  segment: Segment;
  model: string | null;
  selectedModels: string[];
};

export type GalleryCard = {
  id: number;
  creator: string;
  media_type: "image" | "video";
  hasMedia: boolean;
  reactions: number;
  works: number;
  seen?: boolean;
  stats?: Record<string, number>;
  position?: number;
};

type ArtworkDetail = Pick<
  GalleryCard,
  "id" | "media_type" | "hasMedia" | "stats" | "position"
> & {
  older: number | null;
  newer: number | null;
};

type GalleryPage = GalleryWindow & {
  offset: number;
  pageSize: number;
  hasNext: boolean;
  coverage: "missing" | "partial" | "complete";
  cards: GalleryCard[];
  models: string[];
  personal?: PersonalStatus;
  recommendation?: RecommendationStatus;
  content?: GateStatus | null;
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

class InlineDeck {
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
    if (section.parentElement)
      this.lifetime.observe(section.parentElement, { childList: true });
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

export function appendGalleryWindow(
  params: URLSearchParams,
  window: GalleryWindow,
) {
  params.set("day", window.day);
  params.set("segment", window.segment);
  window.selectedModels.forEach((model) => params.append("model", model));
}

export function galleryMedia(
  app: string,
  id: number,
  window?: GalleryWindow,
  cover = false,
) {
  const params = new URLSearchParams({ app_id: app, artwork: String(id) });
  if (window) appendGalleryWindow(params, window);
  if (cover) params.set("cover", "true");
  return `/api/app-media?${params}`;
}

function watchCovers(
  section: HTMLElement,
  sources: Map<HTMLElement, string>,
): () => void {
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
      active = image;
      function done(): void {
        active = undefined;
        next();
      }
      image.addEventListener(
        "load",
        () => {
          image.dataset.loaded = "true";
          done();
        },
        { once: true },
      );
      image.addEventListener(
        "error",
        () => {
          image.remove();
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

  return dispose;
}

export function renderGallery(
  section: HTMLElement,
  views: PersonalView[],
  trackSeen: boolean,
  app: string,
  request: <T>(path: string, body?: unknown) => Promise<T>,
  social: boolean,
  open: (card: GalleryCard, window: GalleryWindow) => void,
): void {
  section.classList.add("daily-gallery");
  let releaseDeck: (() => void) | undefined;
  const controls = element("form");
  const heading = section.querySelector("h4");
  const previousHeading = heading?.textContent ?? "Popular artists";
  const viewChoice = element("select");
  const viewLabel = element("label", "Gallery view");
  for (const id of ["popular", ...views] as View[]) {
    const option = element("option", viewLabels[id]);
    option.value = id;
    viewChoice.append(option);
  }
  viewLabel.append(viewChoice);
  if (views.length) controls.append(viewLabel);
  controls.className = "gallery-controls";
  const date = element("input");
  date.type = "date";
  date.min = "2000-01-01";
  const dateLabel = element("label", "Archive date");
  dateLabel.append(date);
  const segment = element("select");
  for (const [value, label] of [
    ["all", "Full day"],
    ["morning", "Morning"],
    ["evening", "Evening"],
  ] as const) {
    const option = element("option", label);
    option.value = value;
    segment.append(option);
  }
  const segmentLabel = element("label", "Chicago time");
  segmentLabel.append(segment);
  const submit = element("button", "Show artists");
  submit.type = "submit";
  const modelChoice = element("select");
  modelChoice.className = "gallery-model-choice";
  modelChoice.multiple = true;
  modelChoice.size = 4;
  const modelLabel = element("label", "Generation model");
  modelChoice.setAttribute("title", "Choose one or more generation models");
  modelLabel.append(modelChoice);
  modelLabel.hidden = true;
  let modelPanelOpen = false;
  const filterToggle = deckButton(
    "Filters",
    "Filters",
    "gallery-filter-toggle",
    () => {
      modelPanelOpen = !modelPanelOpen;
      modelLabel.hidden = !modelPanelOpen;
      filterToggle.setAttribute("aria-expanded", String(modelPanelOpen));
    },
  );
  filterToggle.setAttribute("aria-expanded", "false");
  filterToggle.hidden = true;
  controls.append(dateLabel, segmentLabel, filterToggle, submit, modelLabel);

  function currentModels(): string[] {
    return [...modelChoice.selectedOptions]
      .map((option) => option.value)
      .filter(Boolean)
      .slice(0, 8);
  }

  function updateModels(selected: string[], options: string[]): void {
    const all = element("option", "All models");
    all.value = "";
    all.selected = selected.length === 0;
    modelChoice.replaceChildren(all);
    for (const name of new Set([...options, ...selected])) {
      const option = element("option", name);
      option.value = name;
      option.selected = selected.includes(name);
      modelChoice.append(option);
    }
    filterToggle.hidden = options.length === 0 && selected.length === 0;
    filterToggle.textContent = selected.length
      ? `Filters · ${selected.length}`
      : "Filters";
    modelLabel.hidden = filterToggle.hidden || !modelPanelOpen;
  }
  const status = element("p");
  status.setAttribute("role", "status");
  const results = element("div");
  results.className = "gallery-results";
  const personalTools = element("div");
  personalTools.className = "gallery-personal";
  personalTools.hidden = true;
  const info = element("p");
  info.setAttribute("role", "status");
  const refresh = element("button", "Refresh follows and reactions");
  refresh.type = "button";
  personalTools.append(info, refresh);
  const recommendations = element("div");
  recommendations.className = "gallery-personal gallery-recommendation";
  recommendations.hidden = true;
  const recommendationInfo = element("p");
  recommendationInfo.setAttribute("role", "status");
  const prepare = element("button", "Prepare recommendations");
  prepare.type = "button";
  recommendations.append(recommendationInfo, prepare);
  const contentControls = element("div");
  contentControls.className = "gallery-personal";
  contentControls.hidden = true;
  const contentInfo = element("p");
  contentInfo.setAttribute("role", "status");
  const checkTags = element("button", "Check artwork tags");
  checkTags.type = "button";
  contentControls.append(contentInfo, checkTags);
  section.append(
    controls,
    contentControls,
    personalTools,
    recommendations,
    status,
    results,
  );
  let generation = 0;
  let clearCovers: (() => void) | undefined;
  let stopSeen: (() => void) | undefined;
  let displayedSignals: string | null = null;
  let poll: number | undefined;
  let recommendationPoll: number | undefined;
  let tagPoll: number | undefined;
  let activeWindow: GalleryWindow | undefined;
  const personalEndpoint = `/api/app-gallery-personal?app_id=${encodeURIComponent(app)}`;

  function openView(): View {
    const choice = viewChoice.value;
    return choice === "followed" ||
      choice === "new" ||
      choice === "for-you" ||
      choice === "emerging"
      ? choice
      : "popular";
  }

  function updatePersonal(current: PersonalStatus): void {
    refresh.disabled = current.refreshing;
    refresh.textContent =
      current.state === "missing"
        ? "Import follows and reactions"
        : "Refresh follows and reactions";
    info.textContent = current.refreshing
      ? "Reading your follows and reactions from Civitai. You can keep browsing."
      : current.failed
        ? current.state === "missing"
          ? "The import did not finish. No personal data was saved."
          : "The import did not finish. Using your previous complete data."
        : current.state === "ready"
          ? "Using your saved follows and reactions."
          : current.state === "stale"
            ? "Your saved follows and reactions may be out of date."
            : "Import your follows and reactions to use this view. Discovery only reads this data.";
    if (current.failed && current.retryAfter > 0)
      info.textContent += ` Try again in about ${current.retryAfter} seconds.`;

    window.clearTimeout(poll);
    if (current.refreshing) {
      poll = window.setTimeout(async () => {
        if (
          !section.isConnected ||
          section.closest("[hidden]") ||
          openView() === "popular"
        )
          return;
        try {
          const latest = await request<PersonalStatus>(personalEndpoint);
          if (!section.isConnected || openView() === "popular") return;
          if (!latest.refreshing && latest.generation !== displayedSignals) {
            await load(date.value, segment.value, 0);
          } else updatePersonal(latest);
        } catch {
          refresh.disabled = false;
          info.textContent = "Refresh status could not be checked.";
        }
      }, 1200);
    }
  }

  refresh.addEventListener("click", async () => {
    refresh.disabled = true;
    try {
      const current = await request<PersonalStatus>(personalEndpoint, {});
      if (section.isConnected && openView() !== "popular")
        updatePersonal(current);
    } catch {
      refresh.disabled = false;
      info.textContent = "Personal data could not be refreshed.";
    }
  });

  function updateContent(data: GateStatus, selected: GalleryWindow): void {
    contentControls.hidden = false;
    checkTags.disabled = Boolean(data.running);
    contentInfo.textContent =
      data.running === "tags"
        ? "Checking artwork tags before showing previews."
        : data.running === "import"
          ? "Updating your Civitai controls."
          : data.failed
            ? "Tag checks could not finish. Unchecked artwork remains hidden."
            : data.queued === false
              ? "No additional artwork in this window needs a tag check."
              : "Tag filtering is on. Discovery hides artwork until its tags are checked.";
    window.clearTimeout(tagPoll);
    if (data.running) {
      tagPoll = window.setTimeout(() => {
        if (section.isConnected && !section.closest("[hidden]")) {
          void load(
            selected.day,
            selected.segment,
            0,
            undefined,
            selected.selectedModels,
          );
        }
      }, 1000);
    }
  }

  checkTags.addEventListener("click", async () => {
    const selected = activeWindow;
    if (!selected) return;
    checkTags.disabled = true;
    try {
      const params = new URLSearchParams({ app_id: app });
      appendGalleryWindow(params, selected);
      const data = await request<GateStatus>(
        `/api/app-gallery-tags?${params}`,
        {},
      );
      if (section.isConnected && activeWindow === selected) {
        if (data.queued && !data.running)
          await load(
            selected.day,
            selected.segment,
            0,
            undefined,
            selected.selectedModels,
          );
        else updateContent(data, selected);
      }
    } catch {
      if (activeWindow === selected) {
        checkTags.disabled = false;
        contentInfo.textContent = "Tag checks could not start.";
      }
    }
  });

  const refreshForPolicy = () => {
    if (section.isConnected && !section.closest("[hidden]")) {
      void load(date.value, segment.value, 0);
    }
  };
  window.addEventListener("discovery-content-change", refreshForPolicy);
  const policyLifecycle = new MutationObserver(() => {
    if (!section.isConnected) {
      window.removeEventListener("discovery-content-change", refreshForPolicy);
      stopSeen?.();
      policyLifecycle.disconnect();
    }
  });
  queueMicrotask(() => {
    if (section.parentElement)
      policyLifecycle.observe(section.parentElement, { childList: true });
  });

  function updateRecommendation(
    current: RecommendationStatus,
    selected: GalleryWindow,
  ) {
    recommendations.hidden = false;
    prepare.textContent = current.ready
      ? "Refresh recommendations"
      : "Prepare recommendations";
    prepare.disabled = current.refreshing || current.busy;
    recommendationInfo.textContent = current.refreshing
      ? "Preparing recommendations for this archive window."
      : current.busy
        ? "Recommendations are being prepared for a different window."
        : current.failed
          ? current.ready
            ? "The refresh did not finish. Showing the previously prepared recommendations."
            : "Recommendations could not be prepared. Try again shortly."
          : current.ready
            ? current.partial
              ? "Some signals could not be matched. Emerging includes only verified follower counts."
              : "Recommendations are ready for this window."
            : "Prepare this window using your reactions, recent work, and public creator details.";
    if (current.refreshing || current.busy) {
      recommendationPoll = window.setTimeout(() => {
        if (
          section.isConnected &&
          !section.closest("[hidden]") &&
          isRecommendation(openView())
        ) {
          void load(
            selected.day,
            selected.segment,
            0,
            undefined,
            selected.selectedModels,
          );
        }
      }, 1400);
    }
  }

  prepare.addEventListener("click", async () => {
    const selected = activeWindow;
    const view = openView();
    if (!selected || !isRecommendation(view)) return;
    prepare.disabled = true;
    recommendationInfo.textContent = "Starting recommendation preparation.";
    try {
      const query = new URLSearchParams({
        app_id: app,
        view,
      });
      appendGalleryWindow(query, selected);
      await request<unknown>(`/api/app-gallery-recommendation?${query}`, {});
      if (
        section.isConnected &&
        isRecommendation(openView()) &&
        activeWindow === selected
      ) {
        await load(
          selected.day,
          selected.segment,
          0,
          undefined,
          selected.selectedModels,
        );
      }
    } catch {
      if (section.isConnected && activeWindow === selected) {
        prepare.disabled = false;
        recommendationInfo.textContent =
          "Recommendation preparation could not start.";
      }
    }
  });

  async function load(
    day: string,
    period: string,
    offset: number,
    snapshot?: string,
    selectedModels: string[] = currentModels(),
  ) {
    const view = openView();
    window.clearTimeout(poll);
    window.clearTimeout(recommendationPoll);
    window.clearTimeout(tagPoll);
    contentControls.hidden = true;
    recommendations.hidden = true;
    activeWindow = undefined;
    personalTools.hidden = view === "popular";
    if (!personalTools.hidden) {
      refresh.disabled = true;
      info.textContent = "Checking saved follows and reactions.";
    }
    if (heading)
      heading.textContent =
        view === "popular" ? previousHeading : viewLabels[view];
    const current = ++generation;
    clearCovers?.();
    stopSeen?.();
    releaseDeck?.();
    status.textContent = "Loading artists…";
    results.setAttribute("aria-busy", "true");
    results.replaceChildren();
    const params = new URLSearchParams({
      app_id: app,
      segment: period,
      offset: String(offset),
    });
    if (day) params.set("day", day);
    selectedModels.forEach((model) => params.append("model", model));
    if (view !== "popular") params.set("view", view);
    if (snapshot) params.set("generation", snapshot);
    try {
      const data = await request<GalleryPage>(`/api/app-gallery?${params}`);
      if (current !== generation || !section.isConnected) return;
      const selected = {
        day: data.day,
        segment: data.segment,
        model: data.model,
        selectedModels: data.selectedModels,
      };
      updateModels(data.selectedModels, data.models);
      activeWindow = selected;
      date.value = data.day;
      segment.value = data.segment;
      if (data.personal) {
        displayedSignals = data.personal.generation;
        updatePersonal(data.personal);
      }
      if (data.content) updateContent(data.content, selected);
      if (data.recommendation)
        updateRecommendation(data.recommendation, selected);
      const coverage = {
        complete: "Archive coverage complete for your allowed ratings.",
        partial: "Archive coverage is partial for your allowed ratings.",
        missing: "No collection coverage recorded for this window.",
      }[data.coverage];
      status.textContent =
        data.personal?.state === "missing" ||
        (isRecommendation(view) && !data.recommendation?.ready)
          ? ""
          : data.cards.length
            ? `Artists ${data.offset + 1}–${data.offset + data.cards.length}. ${coverage}`
            : view === "emerging"
              ? `No eligible smaller creators were confirmed for this window. ${coverage}`
              : `No artists match this window and your global filters. ${coverage}`;
      const cards = element("ol");
      const sources = new Map<HTMLElement, string>();
      const unseen = new Map<HTMLElement, number>();
      cards.className = "gallery-cards artist-deck";
      cards.start = data.offset + 1;
      const deck = new InlineDeck(section);
      releaseDeck = () => deck.dispose();
      for (const card of data.cards) {
        const cell = element("li");
        cell.className = "artist-card";
        const stage = element("div");
        stage.className = "artist-stage";
        const action = element("button");
        action.type = "button";
        action.className = "gallery-card";
        action.setAttribute("aria-label", `Open artwork by ${card.creator}`);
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
        byline.append(
          element("strong", card.creator),
          element("small", data.day),
        );
        title.append(avatar, byline);
        action.append(preview, kind, title);
        const activity = element(
          "span",
          `${card.reactions.toLocaleString()} reactions · ${card.works} ${card.works === 1 ? "work" : "works"}`,
        );
        activity.className = "gallery-activity";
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
        let displayed: ArtworkDetail = {
          ...card,
          newer: null,
          older: null,
        };
        function displayedCard(): GalleryCard {
          return { ...card, ...displayed };
        }
        const openCurrent = () => {
          deck.stop();
          open(displayedCard(), selected);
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
        const play = deckButton(
          "Play video on card",
          "▶",
          "artist-play",
          () => {
            if (deck.stop(stage)) return;
            deck.play(
              stage,
              preview,
              play,
              galleryMedia(app, displayed.id, selected),
            );
          },
        );
        const error = element("span");
        error.className = "artist-error";
        error.setAttribute("role", "status");
        const follow = deckButton(
          "Follow or react",
          "Account actions",
          "artist-account",
          openCurrent,
        );
        follow.hidden = !social;
        const markerCount = Math.min(card.works, 22);
        const markers = Array.from({ length: markerCount }, (_, i) => {
          const index =
            1 +
            Math.round((i * (card.works - 1)) / Math.max(1, markerCount - 1));
          return deckButton(
            `Show artwork ${index} of ${card.works}`,
            "",
            "artist-marker",
            () => void move(index),
          );
        });
        progress.append(...markers);
        let moving = false;
        function paint(initial = false) {
          kind.textContent =
            displayed.media_type === "video"
              ? "Video"
              : view === "emerging"
                ? "Emerging"
                : "Artwork";
          play.hidden = displayed.media_type !== "video" || !displayed.hasMedia;
          const index = displayed.position ?? 1;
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
          older.hidden = newer.hidden = card.works < 2;
          if (card.works < 2)
            markers.forEach((part) => {
              part.disabled = true;
            });
          breakdown.replaceChildren();
          for (const [key, symbol, label] of [
            ["likeCount", "👍", "Likes"],
            ["heartCount", "❤️", "Hearts"],
            ["laughCount", "😆", "Laughs"],
            ["cryCount", "😢", "Cries"],
          ] as const) {
            const count = displayed.stats?.[key];
            if (count === undefined) continue;
            const measure = element(
              "span",
              `${symbol} ${count.toLocaleString()}`,
            );
            measure.setAttribute("aria-label", `${label}: ${count}`);
            breakdown.append(measure);
          }
          if (displayed.hasMedia && displayed.media_type === "image") {
            const src = galleryMedia(app, displayed.id, selected, true);
            if (initial) sources.set(preview, src);
            else {
              const image = element("img");
              image.alt = "";
              image.addEventListener(
                "load",
                () => {
                  image.dataset.loaded = "true";
                },
                { once: true },
              );
              image.addEventListener("error", () => image.remove(), {
                once: true,
              });
              preview.append(image);
              image.src = src;
            }
          }
        }
        async function move(
          destination: "newer" | "older" | number,
        ): Promise<void> {
          if (moving || destination === displayed.position) return;
          const query = new URLSearchParams({
            app_id: app,
            artwork: String(displayed.id),
          });
          query.set(
            typeof destination === "number" ? "position" : "step",
            String(destination),
          );
          appendGalleryWindow(query, selected);
          moving = true;
          error.textContent = "";
          try {
            const updated = await request<ArtworkDetail>(
              `/api/app-gallery-artwork?${query}`,
            );
            if (!stage.isConnected) return;
            deck.stop(stage);
            sources.delete(preview);
            preview.replaceChildren();
            displayed = updated;
            paint();
          } catch {
            if (stage.isConnected)
              error.textContent = "Artwork is unavailable.";
          } finally {
            moving = false;
          }
        }
        if (card.seen) labelSeen(action);
        else if (trackSeen) unseen.set(action, card.id);
        action.addEventListener("click", openCurrent);
        stage.append(action, older, newer, play, follow, error);
        stats.append(breakdown, activity, info);
        cell.append(stage, progress, stats, footer);
        paint(true);
        cards.append(cell);
      }
      if (data.cards.length) results.append(cards);
      if (sources.size) clearCovers = watchCovers(section, sources);
      if (trackSeen) {
        const seenQuery = new URLSearchParams({ app_id: app });
        appendGalleryWindow(seenQuery, selected);
        stopSeen = watchSeen(unseen, (artworks) =>
          request(`/api/app-gallery-seen?${seenQuery}`, { artworks }),
        );
      }
      const pages = element("div");
      pages.className = "actions";
      function pageButton(title: string, next: number) {
        const button = element("button", title);
        button.type = "button";
        button.addEventListener("click", () => {
          status.tabIndex = -1;
          status.focus();
          void load(
            data.day,
            data.segment,
            next,
            (isRecommendation(view)
              ? data.recommendation?.generation
              : data.personal?.generation) ?? undefined,
          );
        });
        pages.append(button);
      }
      if (data.offset > 0)
        pageButton("Previous page", Math.max(0, data.offset - data.pageSize));
      if (data.hasNext) pageButton("Next page", data.offset + data.pageSize);
      if (pages.children.length) results.append(pages);
    } catch {
      if (current !== generation || !section.isConnected) return;
      status.textContent = "The gallery could not be loaded.";
      if (view !== "popular") {
        refresh.disabled = false;
        info.textContent = "Saved personal data could not be loaded.";
      }
      const restart =
        view !== "popular" && (offset > 0 || snapshot !== undefined);
      const retry = element(
        "button",
        restart ? "Back to first page" : "Try again",
      );
      retry.type = "button";
      retry.addEventListener(
        "click",
        () => void load(day, period, restart ? 0 : offset),
      );
      results.append(retry);
    } finally {
      if (current === generation) results.removeAttribute("aria-busy");
    }
  }

  viewChoice.addEventListener(
    "change",
    () => void load(date.value, segment.value, 0),
  );
  modelChoice.addEventListener(
    "change",
    () => void load(date.value, segment.value, 0),
  );
  controls.addEventListener("submit", (event) => {
    event.preventDefault();
    void load(date.value, segment.value, 0);
  });
  // Append the block before dispatching the initial read.
  queueMicrotask(() => void load("", "all", 0));
}
