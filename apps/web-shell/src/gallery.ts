import { appendOnApproach } from "../../../packages/sdk/src/scroll-append";
import {
  mediaFilter,
  mediaSelection,
  type MediaSelection,
} from "../../../packages/sdk/src/content-controls";
import {
  ArtworkDeck,
  renderArtworkCard,
  watchArtworkCovers,
  type ArtistArtwork,
  type ArtworkCarousel,
  type ArtworkReactionAction,
  type ArtworkSelection,
  type ReactionUpdate,
} from "../../../packages/sdk/src/artwork-card";
import type { CreatorFollowAction } from "../../../packages/sdk/src/creator-follow";
import { artworkAppearanceMenu } from "../../../packages/sdk/src/artwork-appearance";
import { modelPicker } from "../../../packages/sdk/src/model-picker";
import { holdArtworkLayout } from "../../../packages/sdk/src/artwork-layout";
import {
  galleryBuildPanel,
  type BuildTransport,
} from "../../../packages/sdk/src/gallery-build";
import {
  archiveCalendar,
  coveredPeriod,
  latestChicagoDay,
  type ArchiveSegment,
  type CalendarData,
} from "../../../packages/sdk/src/archive-calendar";
import {
  applyViewingDefault,
  viewingPreference,
  watchSeen,
} from "../../../packages/sdk/src/viewing-observer";
import {
  decorateCardPage,
  originalCover,
  readCardDecorations,
} from "./card-decorations";
import { cardMenu } from "./card-menu";
import { readGallerySelection, saveGallerySelection } from "./gallery-session";
import { RequestError } from "./request-error";
import { readingScope } from "./reading-session";
import {
  captureViewport,
  layoutKey,
  restoreViewport,
  sameViewport,
  type ViewportPosition,
} from "../../../packages/sdk/src/viewport-position";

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
  tagsChecked?: number | null;
  tagsUnavailable?: number | null;
  tagsExcluded?: number | null;
  failed: boolean;
  queued?: boolean;
  completedForReading?: boolean;
  generation: string | null;
};

type RecommendationStatus = {
  generation: string | null;
  ready: boolean;
  provisional?: boolean;
  refreshing: boolean;
  busy: boolean;
  failed: boolean;
  partial: boolean;
  retryAfter?: number;
  modelPending?: number;
  tagCoverage?: {
    total: number;
    analyzed: number;
    unavailable: number;
    pending: number;
  };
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

type Segment = ArchiveSegment;

export type GalleryWindow = {
  day: string;
  segment: Segment;
  model: string | null;
  selectedModels: string[];
  mediaFilter: MediaSelection;
};

export type GalleryCard = ArtistArtwork;

type GalleryPage = GalleryWindow & {
  offset: number;
  pageSize: number;
  hasNext: boolean;
  pageOrder?: string;
  countsAtStart?: boolean;
  counts?: {
    artists: number;
    images: number;
    videos: number;
    accountHidden: number;
    pendingPolicy: number;
    preferenceHidden: number;
  } | null;
  coverage: "missing" | "partial" | "complete";
  cards: GalleryCard[];
  models: string[];
  personal?: PersonalStatus;
  recommendation?: RecommendationStatus;
  content?: GateStatus | null;
};

export type GalleryPosition = {
  view: View;
  window: GalleryWindow;
  offset: number;
  leading: string;
  representatives: string;
  pages: number;
  viewport: ViewportPosition;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export function appendGalleryWindow(
  params: URLSearchParams,
  window: GalleryWindow,
) {
  params.set("day", window.day);
  params.set("segment", window.segment);
  window.selectedModels.forEach((model) => params.append("model", model));
  if (window.mediaFilter !== "all")
    params.set("media_filter", window.mediaFilter);
}

export function galleryMedia(
  app: string,
  id: number,
  window?: GalleryWindow,
  cover = false,
  poster = false,
) {
  const params = new URLSearchParams({ app_id: app, artwork: String(id) });
  if (window) appendGalleryWindow(params, window);
  if (cover) params.set("cover", "true");
  if (poster) params.set("poster", "true");
  return `/api/app-media?${params}`;
}

export function renderGallery(
  section: HTMLElement,
  views: PersonalView[],
  trackSeen: boolean,
  app: string,
  request: <T>(
    path: string,
    body?: unknown,
    options?: { keepalive?: boolean; signal?: AbortSignal },
  ) => Promise<T>,
  social: boolean,
  decorations: boolean,
  open: (
    card: GalleryCard,
    window: GalleryWindow,
    carousel?: ArtworkCarousel,
    update?: ReactionUpdate,
  ) => void,
  openAccountActions?: (
    area: HTMLElement,
    artwork: number,
    window: GalleryWindow,
    update: ReactionUpdate,
  ) => void,
  position?: GalleryPosition,
  collections = false,
  hideArtist?: () => void,
  react?: (
    window: GalleryWindow,
    ...command: Parameters<ArtworkReactionAction>
  ) => ReturnType<ArtworkReactionAction>,
  follow?: (
    window: GalleryWindow,
    ...command: Parameters<CreatorFollowAction>
  ) => ReturnType<CreatorFollowAction>,
  buildTransport?: BuildTransport,
): () => GalleryPosition | undefined {
  section.classList.add("daily-gallery");
  const historyOwner = readingScope();
  let releaseDeck: (() => void) | undefined;
  let stopAppending: (() => void) | undefined;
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
  const resume =
    position && (position.view === "popular" || views.includes(position.view))
      ? position
      : undefined;
  if (resume) viewChoice.value = resume.view;
  let painted: Omit<GalleryPosition, "viewport"> | undefined;
  let markReadingCounts: (() => void) | undefined;
  viewLabel.append(viewChoice);
  const toolbar = element("div");
  toolbar.className = "gallery-toolbar";
  controls.append(toolbar);
  if (views.length) toolbar.append(viewLabel);
  controls.className = "gallery-controls";
  const date = element("input");
  date.type = "date";
  date.min = "2000-01-01";
  date.max = latestChicagoDay();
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
  let lastCoverage: GalleryPage["coverage"] | undefined;
  const build =
    buildTransport &&
    galleryBuildPanel(
      section,
      buildTransport,
      (selected) => {
        calendar.clearCoverage();
        if (date.value !== selected.day) return;
        const target =
          lastCoverage === "complete"
            ? (segment.value as Segment)
            : selected.segment;
        void load(selected.day, target, 0);
      },
      ({ selection, phase, workingElsewhere }) => {
        if (
          workingElsewhere ||
          painted?.representatives ||
          date.value !== selection.day ||
          (segment.value !== selection.segment && selection.segment !== "all")
        )
          return;
        if (phase === "working")
          status.textContent =
            "Gallery results will update when this archive period is verified.";
        else if (phase === "failed" || phase === "paused")
          status.textContent =
            "This archive period is not verified yet. Any saved artwork has been kept.";
      },
    );
  const calendar = archiveCalendar(
    () => ({ day: date.value, segment: segment.value as Segment }),
    (selected, exact) => {
      date.value = selected.day;
      segment.value = selected.segment;
      calendar.update();
      void load(
        selected.day,
        selected.segment,
        0,
        undefined,
        undefined,
        undefined,
        !exact,
      );
    },
    monthCoverage,
    build ? (selected, focus) => build.open(selected, focus) : undefined,
  );
  calendar.root.inert = true;
  viewChoice.disabled = true;
  const datePair = element("div");
  let windowDraft = 0;
  datePair.className = "gallery-date-pair";
  datePair.append(dateLabel, calendar.root);
  date.addEventListener("input", () => {
    windowDraft++;
    calendar.update();
  });
  segment.addEventListener("change", () => windowDraft++);
  date.addEventListener("focus", () => {
    date.max = latestChicagoDay();
  });
  function monthCoverage(month: string, signal: AbortSignal) {
    const params = new URLSearchParams({ app_id: app, month });
    return request<CalendarData>(
      `/api/app-gallery-calendar?${params}`,
      undefined,
      { signal },
    );
  }
  const submit = element("button", "Show artists");
  submit.type = "submit";
  submit.disabled = true;
  const models = modelPicker(() => void load(date.value, segment.value, 0));
  const mediaPreferenceKey = `discovery-display-media:${app}`;
  const displayEndpoint = `/api/gallery-display?${new URLSearchParams({ app_id: app })}`;
  type DisplayPreference = {
    media: MediaSelection;
    saved: boolean;
    viewedDefault?: "show" | "dim";
  };
  let savedMedia: MediaSelection = "all";
  const mediaChoice = mediaFilter("Media type", savedMedia);
  mediaChoice.select.disabled = true;
  const mediaStatus = element("p");
  mediaStatus.className = "gallery-filter-status";
  mediaStatus.setAttribute("role", "status");
  const mediaControls = element("div");
  mediaControls.append(mediaChoice.label, mediaStatus);
  const filterPanel = element("div");
  filterPanel.className = "gallery-filter-panel";
  filterPanel.hidden = true;
  filterPanel.append(mediaControls, models.root);
  let modelPanelOpen = false;
  const filterToggle = element("button", "Filters");
  filterToggle.type = "button";
  filterToggle.className = "gallery-filter-toggle";
  filterToggle.addEventListener("click", () => {
    modelPanelOpen = !modelPanelOpen;
    filterPanel.hidden = !modelPanelOpen;
    filterToggle.setAttribute("aria-expanded", String(modelPanelOpen));
  });
  filterToggle.setAttribute("aria-expanded", "false");
  toolbar.append(datePair, segmentLabel, filterToggle, submit);

  const currentModels = models.selection;
  function updateModels(selected: string[], options: string[]): void {
    models.update(selected, options);
    const count = selected.length + Number(mediaChoice.value() !== "all");
    filterToggle.textContent = count ? `Filters \u00b7 ${count}` : "Filters";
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
  const tagCoverage = element("p");
  const tagPreparation = element("progress");
  tagPreparation.setAttribute(
    "aria-label",
    "Preparing tag-based recommendations",
  );
  tagCoverage.hidden = true;
  tagPreparation.hidden = true;
  const prepare = element("button", "Prepare recommendations");
  prepare.type = "button";
  recommendations.append(
    recommendationInfo,
    tagCoverage,
    tagPreparation,
    prepare,
  );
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
    ...(build ? [build.root] : []),
    contentControls,
    personalTools,
    recommendations,
    status,
    results,
  );
  const viewedControl = trackSeen
    ? viewingPreference(section, { app, initial: "dim", allowHide: false })
    : undefined;
  if (viewedControl) toolbar.append(viewedControl);
  toolbar.append(artworkAppearanceMenu());
  controls.append(filterPanel);
  let generation = 0;
  let clearCovers: ReturnType<typeof watchArtworkCovers> | undefined;
  let stopSeen: ReturnType<typeof watchSeen> | undefined;
  let releaseLayout: (() => void) | undefined;
  let displayedSignals: string | null = null;
  let poll: number | undefined;
  let personalRead: AbortController | undefined;
  let recommendationPoll: number | undefined;
  let recommendationRead: AbortController | undefined;
  let displayedRecommendation: string | null = null;
  let tagPoll: number | undefined;
  let activeWindow: GalleryWindow | undefined;
  let restoringSelection: AbortController | undefined;
  let initialPage: AbortController | undefined;
  let initializingDisplay = true;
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

  function retirePersonalRead(): void {
    window.clearTimeout(poll);
    personalRead?.abort();
    personalRead = undefined;
  }

  function personalViewIsCurrent(version: number): boolean {
    return (
      version === generation &&
      section.isConnected &&
      !section.closest("[hidden]") &&
      openView() !== "popular"
    );
  }

  function transientPersonalError(error: unknown): boolean {
    const status = error instanceof RequestError ? error.httpStatus : undefined;
    return (
      status === undefined || status >= 500 || status === 408 || status === 429
    );
  }

  async function applyPersonalStatus(
    current: PersonalStatus,
    version: number,
  ): Promise<void> {
    if (!personalViewIsCurrent(version)) return;
    if (!current.refreshing && current.generation !== displayedSignals) {
      await load(date.value, segment.value, 0);
    } else updatePersonal(current);
  }

  function checkPersonalAfter(
    version: number,
    delay: number,
    retries: number,
  ): void {
    window.clearTimeout(poll);
    poll = window.setTimeout(async () => {
      if (!personalViewIsCurrent(version)) return;
      const read = new AbortController();
      personalRead = read;
      try {
        const latest = await request<PersonalStatus>(
          personalEndpoint,
          undefined,
          { signal: read.signal },
        );
        if (!read.signal.aborted) await applyPersonalStatus(latest, version);
      } catch (error) {
        if (read.signal.aborted || !personalViewIsCurrent(version)) return;
        if (retries && transientPersonalError(error)) {
          info.textContent =
            "Activity status is temporarily unavailable. Checking again without restarting the import.";
          checkPersonalAfter(version, 1500, retries - 1);
        } else {
          refresh.disabled = false;
          info.textContent = "Refresh status could not be checked.";
        }
      } finally {
        if (personalRead === read) personalRead = undefined;
      }
    }, delay);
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

    retirePersonalRead();
    if (current.refreshing) checkPersonalAfter(generation, 1200, 2);
  }

  refresh.addEventListener("click", async () => {
    const version = generation;
    retirePersonalRead();
    refresh.disabled = true;
    try {
      const current = await request<PersonalStatus>(personalEndpoint, {});
      await applyPersonalStatus(current, version);
    } catch (error) {
      if (!personalViewIsCurrent(version)) return;
      if (transientPersonalError(error)) {
        info.textContent =
          "The import reply was not confirmed. Checking its status without restarting the import.";
        checkPersonalAfter(version, 1200, 2);
      } else {
        refresh.disabled = false;
        info.textContent = "Personal data could not be refreshed.";
      }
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
            : data.completedForReading
              ? "Tag checks finished. Show artists to include newly eligible work without changing this reading order."
              : data.queued === false
                ? "No additional artwork in this window needs a tag check."
                : "Tag filtering is on. Discovery hides artwork until its tags are checked.";
    if (data.running === "tags" && data.tagsChecked)
      contentInfo.textContent += ` ${data.tagsChecked.toLocaleString()} checked so far.`;
    if (data.tagsUnavailable || data.tagsExcluded) {
      contentInfo.textContent += ` Latest check: ${(data.tagsUnavailable ?? 0).toLocaleString()} with unavailable tag evidence, ${(data.tagsExcluded ?? 0).toLocaleString()} excluded by checked tags.`;
    }
    window.clearTimeout(tagPoll);
    if (data.running) {
      tagPoll = window.setTimeout(async () => {
        if (
          !section.isConnected ||
          section.closest("[hidden]") ||
          activeWindow !== selected
        )
          return;
        try {
          const fresh = await request<GateStatus>("/api/content-controls");
          if (!section.isConnected || activeWindow !== selected) return;
          if (fresh.running) updateContent(fresh, selected);
          else if (data.running === "import" || !painted?.representatives)
            await load(
              selected.day,
              selected.segment,
              0,
              undefined,
              selected.selectedModels,
            );
          else {
            updateContent(
              { ...fresh, queued: false, completedForReading: !fresh.failed },
              selected,
            );
            if (!fresh.failed) {
              markReadingCounts?.();
            }
          }
        } catch {
          if (section.isConnected && activeWindow === selected) {
            checkTags.disabled = false;
            contentInfo.textContent =
              "Tag status could not be checked. Existing content controls still apply.";
          }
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
        if (data.queued && !data.running && !painted?.representatives)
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
      calendar.clearCoverage();
      const last = painted && { ...painted, viewport: captureViewport() };
      void load(
        last?.window.day ?? date.value,
        last?.window.segment ?? segment.value,
        last?.offset ?? 0,
        undefined,
        last?.window.selectedModels,
        last,
      );
    }
  };
  window.addEventListener("discovery-content-change", refreshForPolicy);
  window.addEventListener("discovery-gallery-preferences", refreshForPolicy);
  const policyLifecycle = new MutationObserver(() => {
    if (!section.isConnected) {
      window.removeEventListener("discovery-content-change", refreshForPolicy);
      window.removeEventListener(
        "discovery-gallery-preferences",
        refreshForPolicy,
      );
      calendar.dispose();
      build?.dispose();
      restoringSelection?.abort();
      initialPage?.abort();
      retirePersonalRead();
      recommendationRead?.abort();
      window.clearTimeout(recommendationPoll);
      stopAppending?.();
      stopSeen?.(true);
      releaseLayout?.();
      releaseLayout = undefined;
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
    const tags = current.tagCoverage;
    tagCoverage.hidden = !tags?.total;
    tagPreparation.hidden = !tags?.total || !current.refreshing;
    if (tags?.total) {
      tagCoverage.textContent = `${tags.analyzed.toLocaleString()} of ${tags.total.toLocaleString()} creator previews analyzed. ${tags.unavailable.toLocaleString()} unavailable, ${tags.pending.toLocaleString()} remaining.`;
      tagPreparation.max = tags.total;
      tagPreparation.value = tags.analyzed + tags.unavailable;
    }
    prepare.textContent = current.failed
      ? tags?.total
        ? "Retry tag preparation"
        : "Retry recommendations"
      : current.ready
        ? tags?.pending
          ? "Continue tag preparation"
          : current.modelPending
            ? "Continue recommendation preparation"
            : "Refresh recommendations"
        : "Prepare recommendations";
    const wait = current.retryAfter ?? 0;
    prepare.disabled = current.refreshing || current.busy || wait > 0;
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
            : current.provisional
              ? "Showing a preliminary order based on your saved activity. Prepare recommendations to match artwork tags."
              : "Prepare this window using your reactions, recent work, and public creator details.";
    if (current.modelPending && !current.failed && !current.refreshing)
      recommendationInfo.textContent += ` Model checks still pending for ${current.modelPending.toLocaleString()} creator previews.`;
    if (wait)
      recommendationInfo.textContent += current.failed
        ? ` Try again in about ${wait} seconds.`
        : ` Next preparation will be available in about ${wait} seconds.`;
    if (current.refreshing || current.busy || wait) {
      recommendationPoll = window.setTimeout(
        () => {
          if (
            section.isConnected &&
            !section.closest("[hidden]") &&
            isRecommendation(openView())
          ) {
            void checkRecommendation(selected);
          }
        },
        wait ? 1000 * wait + 250 : 1400,
      );
    }
  }

  async function checkRecommendation(selected: GalleryWindow): Promise<void> {
    const view = openView();
    if (
      !isRecommendation(view) ||
      activeWindow !== selected ||
      !section.isConnected ||
      section.closest("[hidden]")
    )
      return;
    window.clearTimeout(recommendationPoll);
    recommendationRead?.abort();
    const read = new AbortController();
    recommendationRead = read;
    const version = generation;
    const query = new URLSearchParams({ app_id: app, view });
    appendGalleryWindow(query, selected);
    try {
      const next = await request<RecommendationStatus>(
        `/api/app-gallery-recommendation?${query}`,
        undefined,
        { signal: read.signal },
      );
      if (
        read.signal.aborted ||
        version !== generation ||
        activeWindow !== selected ||
        !section.isConnected
      )
        return;
      if (
        next.ready &&
        next.generation &&
        next.generation !== displayedRecommendation
      ) {
        await load(
          selected.day,
          selected.segment,
          0,
          next.generation,
          selected.selectedModels,
        );
      } else updateRecommendation(next, selected);
    } catch {
      if (
        !read.signal.aborted &&
        version === generation &&
        section.isConnected
      ) {
        recommendationInfo.textContent =
          "Preparation status is temporarily unavailable. The current gallery is unchanged.";
        recommendationPoll = window.setTimeout(
          () => void checkRecommendation(selected),
          4_000,
        );
      }
    } finally {
      if (recommendationRead === read) recommendationRead = undefined;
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
        await checkRecommendation(selected);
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
    restore?: GalleryPosition,
    preferAvailable = false,
    readOrder?: string,
    keepWindowDraft = false,
  ) {
    if (initializingDisplay) return;
    restoringSelection?.abort();
    initialPage?.abort();
    const opening = new AbortController();
    initialPage = opening;
    const requestedDraft = windowDraft;
    const view = openView();
    const previousWindow = activeWindow;
    retirePersonalRead();
    window.clearTimeout(recommendationPoll);
    recommendationRead?.abort();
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
    painted = undefined;
    markReadingCounts = undefined;
    releaseLayout?.();
    releaseLayout = restore ? holdArtworkLayout(results) : undefined;
    clearCovers?.();
    stopAppending?.();
    stopAppending = undefined;
    stopSeen?.(true);
    releaseDeck?.();
    status.textContent = "Loading artists…";
    results.setAttribute("aria-busy", "true");
    results.replaceChildren();
    if (restore && results.style.minBlockSize)
      window.scrollTo({ top: restore.viewport.scroll, behavior: "instant" });
    const params = new URLSearchParams({
      app_id: app,
      segment: period,
      offset: String(offset),
      preserve_order: String(!isRecommendation(view)),
    });
    if (day) params.set("day", day);
    if (preferAvailable) params.set("prefer_available", "true");
    if (mediaChoice.value() !== "all")
      params.set("media_filter", mediaChoice.value());
    selectedModels.forEach((model) => params.append("model", model));
    if (view !== "popular") params.set("view", view);
    if (snapshot) params.set("generation", snapshot);
    if (readOrder) params.set("page_order", readOrder);
    try {
      const data = await request<GalleryPage>(
        `/api/app-gallery?${params}`,
        undefined,
        { signal: opening.signal },
      );
      if (
        opening.signal.aborted ||
        current !== generation ||
        !section.isConnected
      )
        return;
      const selected = {
        day: data.day,
        segment: data.segment,
        model: data.model,
        selectedModels: data.selectedModels,
        mediaFilter: data.mediaFilter,
      };
      const leading = layoutKey(data.cards.map((card) => card.id));
      const activeSnapshot =
        (isRecommendation(view)
          ? data.recommendation?.generation
          : data.personal?.generation) ?? undefined;
      async function readPage(
        at: number,
        signal: AbortSignal,
      ): Promise<GalleryPage> {
        const query = new URLSearchParams({ app_id: app, offset: String(at) });
        appendGalleryWindow(query, selected);
        if (view !== "popular") query.set("view", view);
        if (data.pageOrder) query.set("page_order", data.pageOrder);
        if (activeSnapshot) query.set("generation", activeSnapshot);
        const page = await request<GalleryPage>(
          `/api/app-gallery?${query}`,
          undefined,
          { signal },
        );
        if (
          signal.aborted ||
          current !== generation ||
          !section.isConnected ||
          section.closest("[hidden]") ||
          page.offset !== at ||
          page.day !== data.day ||
          page.segment !== data.segment ||
          page.pageSize !== data.pageSize ||
          page.mediaFilter !== selected.mediaFilter ||
          page.selectedModels.join("\n") !==
            selected.selectedModels.join("\n") ||
          page.pageOrder !== data.pageOrder
        )
          throw new RequestError(
            "The gallery changed. Start again on page one.",
            "gallery-outdated",
          );
        return page;
      }

      const nearSame = Boolean(
        restore &&
        restore.offset === data.offset &&
        restore.view === view &&
        restore.leading === leading &&
        restore.window.day === data.day &&
        restore.window.segment === data.segment &&
        restore.window.mediaFilter === data.mediaFilter &&
        restore.window.selectedModels.join("\n") ===
          data.selectedModels.join("\n") &&
        sameViewport(restore.viewport),
      );
      const replay: GalleryPage[] = [data];
      const representativeIds = data.cards.map((card) => card.id);
      let unchanged = false;
      if (restore && nearSame && data.cards.length) {
        const controller = new AbortController();
        restoringSelection = controller;
        const budget = window.setTimeout(() => controller.abort(), 4_000);
        try {
          while (
            replay.length < restore.pages &&
            replay.at(-1)?.hasNext &&
            (data.pageOrder || activeSnapshot)
          ) {
            const page = await readPage(
              data.offset + replay.length * data.pageSize,
              controller.signal,
            );
            replay.push(page);
            representativeIds.push(...page.cards.map((card) => card.id));
          }
          unchanged =
            replay.length === restore.pages &&
            layoutKey(representativeIds) === restore.representatives;
        } catch {
          // An expired projection or exhausted time budget returns to the fresh first page.
        } finally {
          window.clearTimeout(budget);
          if (restoringSelection === controller) restoringSelection = undefined;
        }
        if (current !== generation || !section.isConnected) return;
        if (!unchanged) {
          replay.length = 1;
          representativeIds.length = data.cards.length;
        }
      }
      const displayedPage = replay.at(-1) ?? data;
      updateModels(data.selectedModels, data.models);
      activeWindow = selected;
      lastCoverage = data.coverage;
      if (!keepWindowDraft && windowDraft === requestedDraft) {
        date.value = data.day;
        date.max = latestChicagoDay();
        segment.value = data.segment;
        calendar.update();
      }
      if (data.coverage === "complete") build?.hide();
      else if (build) build.open(selected);
      if (data.coverage === "complete")
        saveGallerySelection(app, {
          day: data.day,
          segment: data.segment,
          view,
          models: data.selectedModels,
        });
      if (data.personal) {
        displayedSignals = data.personal.generation;
        updatePersonal(data.personal);
      }
      if (data.content) updateContent(data.content, selected);
      displayedRecommendation = data.recommendation?.generation ?? null;
      if (data.recommendation)
        updateRecommendation(data.recommendation, selected);
      const coverage = {
        complete: "Archive coverage complete.",
        partial: "Archive coverage is partial for your allowed ratings.",
        missing: "No collection coverage recorded for this window.",
      }[data.coverage];
      status.textContent =
        data.personal?.state === "missing" ||
        (isRecommendation(view) &&
          !data.recommendation?.ready &&
          !data.recommendation?.provisional)
          ? ""
          : data.cards.length
            ? `Artists ${data.offset + 1}–${data.offset + data.cards.length}. ${coverage}`
            : view === "emerging"
              ? `No eligible smaller creators were confirmed for this window. ${coverage}`
              : `No artists match this window and your global filters. ${coverage}`;
      const cards = element("ol");
      const displayed = new Set<number>();
      const counts = data.counts;
      let countsAtStart = Boolean(data.countsAtStart);
      const countLabel = (count: number, unit: string) =>
        `${count.toLocaleString()} ${unit}${count === 1 ? "" : "s"}`;
      function updateCount() {
        if (
          !counts ||
          (!counts.artists &&
            !counts.accountHidden &&
            !counts.pendingPolicy &&
            !counts.preferenceHidden) ||
          data.personal?.state === "missing" ||
          (isRecommendation(view) &&
            !data.recommendation?.ready &&
            !data.recommendation?.provisional)
        )
          return;
        const showing = cards.children.length;
        status.textContent =
          (showing
            ? `Artists ${data.offset + 1}\u2013${data.offset + showing}. `
            : "No artists on this page. ") +
          `${countLabel(counts.artists, "artist")} \u00b7 ${countLabel(counts.images, "image")}` +
          (counts.videos
            ? ` \u00b7 ${countLabel(counts.videos, "video")}`
            : "") +
          ` \u00b7 showing ${showing.toLocaleString()}. ` +
          (counts.accountHidden
            ? `${counts.accountHidden.toLocaleString()} hidden by Civitai controls. `
            : "") +
          (counts.pendingPolicy
            ? `${counts.pendingPolicy.toLocaleString()} awaiting tag checks. `
            : "") +
          (counts.preferenceHidden
            ? `${counts.preferenceHidden.toLocaleString()} hidden by Gallery preferences. `
            : "") +
          (countsAtStart
            ? "Totals are from the start of this view. Show artists to refresh. "
            : "") +
          coverage;
      }
      markReadingCounts = () => {
        countsAtStart = true;
        updateCount();
      };
      cards.className = "gallery-cards artist-deck";
      cards.start = data.offset + 1;
      const deck = new ArtworkDeck(
        section,
        document.getElementById("navigation") ?? undefined,
      );
      const parameters = new URLSearchParams({ app_id: app });
      appendGalleryWindow(parameters, selected);
      async function readDecorations(ids: Iterable<number>) {
        const result = await readCardDecorations(request, parameters, ids);
        return current === generation && section.isConnected ? result : {};
      }
      releaseDeck = () => deck.dispose();
      const menu = cardMenu(
        app,
        (query) => appendGalleryWindow(query, selected),
        request,
        {
          collections,
          hideArtist,
        },
      );
      function mount(incoming: GalleryPage["cards"]) {
        const sources = new Map<HTMLElement, string>();
        const unseen = new Map<HTMLElement, () => number>();
        const lookup = new Map<number, ReturnType<typeof renderArtworkCard>>();
        for (const card of incoming) {
          if (displayed.has(card.id)) continue;
          displayed.add(card.id);
          const rendered = renderArtworkCard(
            card,
            {
              element: "li",
              autoPlay: true,
              archiveDay: data.day,
              react: react
                ? (...command) => react(selected, ...command)
                : undefined,
              follow: follow
                ? (...command) => follow(selected, ...command)
                : undefined,
              readDecoration: decorations
                ? async (id) => (await readDecorations([id]))[String(id)]
                : undefined,
              accountActions:
                social && openAccountActions
                  ? (area, artwork, update) =>
                      openAccountActions(area, artwork, selected, update)
                  : undefined,
              media: (id, cover) => galleryMedia(app, id, selected, cover),
              poster: (id) => galleryMedia(app, id, selected, false, true),
              recoverCover: originalCover,
              focusFallback: submit,
              menu,
              navigate: (id, destination) => {
                const query = new URLSearchParams({
                  app_id: app,
                  artwork: String(id),
                });
                query.set(
                  typeof destination === "number" ? "position" : "step",
                  String(destination),
                );
                appendGalleryWindow(query, selected);
                return request<ArtworkSelection>(
                  `/api/app-gallery-artwork?${query}`,
                );
              },
              reproject: (creator, position) => {
                const query = new URLSearchParams({
                  app_id: app,
                  creator,
                  position: String(position),
                });
                appendGalleryWindow(query, selected);
                return request<ArtworkSelection>(
                  `/api/app-gallery-creator?${query}`,
                );
              },
              removed: (_artwork, reason) => {
                painted = undefined;
                unseen.delete(rendered.trigger);
                lookup.delete(card.id);
                if (current === generation && section.isConnected) {
                  markReadingCounts?.();
                  status.append(
                    reason === "filtered"
                      ? " An artwork no longer matches your content controls."
                      : " An artwork is no longer available.",
                  );
                }
              },
              open: (artwork, _, carousel, update) =>
                open(artwork, selected, carousel, update),
            },
            deck,
            sources,
          );
          if (trackSeen) unseen.set(rendered.trigger, rendered.artwork);
          cards.append(rendered.element);
          lookup.set(card.id, rendered);
        }
        return { sources, unseen, lookup };
      }

      const { sources, unseen, lookup } = mount(
        replay.flatMap((page) => page.cards),
      );
      if (data.cards.length) results.append(cards);
      updateCount();
      if (data.cards.length)
        painted = {
          view,
          window: selected,
          offset: data.offset,
          leading,
          representatives: layoutKey(representativeIds),
          pages: replay.length,
        };
      if (sources.size || decorations)
        clearCovers = watchArtworkCovers(section, sources, originalCover);
      function decorate(recent: typeof lookup) {
        if (!decorations || !recent.size) return;
        void readDecorations(recent.keys())
          .then((data) => {
            if (current !== generation || !section.isConnected) return;
            clearCovers?.add(decorateCardPage(parameters, recent, data));
          })
          .catch(() => undefined);
      }
      decorate(lookup);
      if (trackSeen) {
        const seenQuery = new URLSearchParams({ app_id: app });
        appendGalleryWindow(seenQuery, selected);
        stopSeen = watchSeen(
          unseen,
          async (artworks, leaving) =>
            (
              await request<{ viewed: number[] }>(
                `/api/app-gallery-seen?${seenQuery}`,
                { artworks, reading_scope: historyOwner },
                { keepalive: leaving },
              )
            ).viewed,
          { markCreator: true },
        );
      }
      const pages = element("div");
      pages.className = "actions";
      let next = displayedPage.offset + data.pageSize;
      function pageButton(title: string, jump: () => number) {
        const button = element("button", title);
        button.type = "button";
        button.addEventListener("click", () => {
          status.tabIndex = -1;
          status.focus();
          void load(
            data.day,
            data.segment,
            jump(),
            activeSnapshot,
            selected.selectedModels,
            undefined,
            false,
            data.pageOrder,
          );
        });
        pages.append(button);
        return button;
      }
      if (data.offset > 0)
        pageButton("Previous page", () =>
          Math.max(0, data.offset - data.pageSize),
        );
      const jumpAhead = displayedPage.hasNext
        ? pageButton("Next page", () => next)
        : undefined;
      if (pages.children.length) results.append(pages);
      if (displayedPage.hasNext && (data.pageOrder || activeSnapshot)) {
        stopAppending = appendOnApproach(
          results,
          async (signal) => {
            const page = await readPage(next, signal);
            representativeIds.push(...page.cards.map((card) => card.id));
            if (painted) {
              painted.pages++;
              painted.representatives = layoutKey(representativeIds);
            }
            const batch = mount(page.cards);
            next += page.pageSize;
            if (jumpAhead && !page.hasNext) jumpAhead.remove();
            if (batch.sources.size) {
              if (clearCovers) clearCovers.add(batch.sources);
              else
                clearCovers = watchArtworkCovers(
                  section,
                  batch.sources,
                  originalCover,
                );
            }
            for (const [node, resolver] of batch.unseen)
              stopSeen?.observe(node, resolver);
            decorate(batch.lookup);
            countsAtStart ||= Boolean(page.countsAtStart);
            updateCount();
            return {
              more: page.hasNext,
              done:
                next >= 12012 && counts && counts.artists > next
                  ? "This reading session reached its limit. Narrow the gallery filters to see more artists."
                  : undefined,
            };
          },
          (error) =>
            error instanceof RequestError && error.code === "gallery-outdated"
              ? () =>
                  void load(
                    selected.day,
                    selected.segment,
                    0,
                    undefined,
                    selected.selectedModels,
                  )
              : undefined,
        );
      }
      if (restore) restoreViewport(restore.viewport, unchanged);
      else if (
        !previousWindow ||
        selected.day !== previousWindow.day ||
        selected.segment !== previousWindow.segment
      )
        restoreViewport(undefined, false);
    } catch {
      if (current !== generation || !section.isConnected) return;
      status.textContent = "The gallery could not be loaded.";
      if (view !== "popular") {
        refresh.disabled = false;
        info.textContent = "Saved personal data could not be loaded.";
      }
      const restart =
        readOrder !== undefined ||
        (view !== "popular" && (offset > 0 || snapshot !== undefined));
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
      if (initialPage === opening) initialPage = undefined;
      if (current === generation) {
        releaseLayout?.();
        releaseLayout = undefined;
        results.removeAttribute("aria-busy");
      }
    }
  }

  viewChoice.addEventListener(
    "change",
    () => void load(date.value, segment.value, 0),
  );
  let pendingMediaWindow: { day: string; period: string } | undefined;
  let savingMedia = false;
  controls.addEventListener("submit", (event) => {
    event.preventDefault();
    if (savingMedia) {
      pendingMediaWindow = { day: date.value, period: segment.value };
      return;
    }
    void load(date.value, segment.value, 0);
  });
  async function initialRead(): Promise<void> {
    if (!section.isConnected || generation) return;
    try {
      let current = await request<DisplayPreference>(displayEndpoint);
      if (!section.isConnected || generation) return;
      if (viewedControl && current.viewedDefault)
        applyViewingDefault(section, viewedControl, current.viewedDefault);
      let prior: MediaSelection = "all";
      try {
        prior = mediaSelection(localStorage.getItem(mediaPreferenceKey));
      } catch {
        // Browser storage is optional.
      }
      if (!current.saved && prior !== "all")
        current = await request<DisplayPreference>(displayEndpoint, {
          media: prior,
          if_missing: true,
        });
      if (!section.isConnected || generation) return;
      savedMedia = mediaSelection(current.media);
      mediaChoice.select.value = savedMedia;
      try {
        localStorage.removeItem(mediaPreferenceKey);
      } catch {
        /* Browser storage is optional. */
      }
    } catch {
      mediaStatus.textContent =
        "The saved media choice could not be checked. Using all media.";
    } finally {
      initializingDisplay = false;
      calendar.root.inert = false;
      viewChoice.disabled = false;
      mediaChoice.select.disabled = false;
      submit.disabled = false;
    }
    if (!section.isConnected || generation) return;
    if (windowDraft) {
      status.textContent =
        "Choose Show artists to open the selected archive window.";
      return;
    }
    if (resume && resume.window.mediaFilter === mediaChoice.value())
      return load(
        resume.window.day,
        resume.window.segment,
        resume.offset,
        undefined,
        resume.window.selectedModels,
        resume,
      );
    const saved = readGallerySelection(app);
    if (!saved) return load("", "all", 0);
    const controller = new AbortController();
    restoringSelection = controller;
    status.textContent = "Checking your last saved gallery window.";
    const supported =
      saved.view === "popular" || views.some((view) => view === saved.view);
    let covered: Segment | undefined;
    try {
      const data = await monthCoverage(
        saved.day.slice(0, 7),
        controller.signal,
      );
      covered = coveredPeriod(
        data.days.find((entry) => entry.day === saved.day),
        saved.segment,
      );
    } catch {
      // Fall back to the core's current choice if the saved window can't be confirmed.
    } finally {
      if (restoringSelection === controller) restoringSelection = undefined;
    }
    if (controller.signal.aborted || !section.isConnected) return;
    if (windowDraft) {
      status.textContent =
        "Choose Show artists to open the selected archive window.";
      return;
    }
    if (supported) viewChoice.value = saved.view;
    return covered
      ? load(saved.day, covered, 0, undefined, saved.models)
      : load("", "all", 0);
  }
  // Append the block before dispatching the initial read.
  queueMicrotask(() => void initialRead());
  mediaChoice.select.addEventListener("change", async () => {
    const chosen = mediaChoice.value();
    const shown = activeWindow ?? { day: date.value, segment: segment.value };
    savingMedia = true;
    mediaChoice.select.disabled = true;
    mediaStatus.textContent = "";
    let saved = false;
    try {
      const current = await request<DisplayPreference>(displayEndpoint, {
        media: chosen,
      });
      if (!section.isConnected || section.closest("[hidden]")) return;
      savedMedia = mediaSelection(current.media);
      mediaChoice.select.value = savedMedia;
      saved = true;
    } catch {
      mediaChoice.select.value = savedMedia;
      mediaStatus.textContent =
        "The media choice could not be saved. The previous filter is unchanged.";
    } finally {
      savingMedia = false;
      mediaChoice.select.disabled = false;
      const explicit = pendingMediaWindow;
      pendingMediaWindow = undefined;
      if (section.isConnected && !section.closest("[hidden]")) {
        if (explicit) void load(explicit.day, explicit.period, 0);
        else if (saved) {
          const keepDraft =
            date.value !== shown.day || segment.value !== shown.segment;
          void load(
            shown.day,
            shown.segment,
            0,
            undefined,
            undefined,
            undefined,
            false,
            undefined,
            keepDraft,
          );
        }
      }
    }
  });
  return () =>
    section.isConnected && painted
      ? { ...painted, viewport: captureViewport() }
      : undefined;
}
