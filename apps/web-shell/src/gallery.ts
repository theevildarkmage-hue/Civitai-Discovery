export type PersonalView = "followed" | "new";
type View = "popular" | PersonalView;

type PersonalStatus = {
  state: "missing" | "ready" | "stale";
  refreshing: boolean;
  failed: boolean;
  retryAfter: number;
  generation: string | null;
};

const viewLabels: Record<View, string> = {
  popular: "Popular",
  followed: "Followed First",
  new: "New to You",
};

type Segment = "all" | "morning" | "evening";

export type GalleryWindow = { day: string; segment: Segment };

export type GalleryCard = {
  id: number;
  creator: string;
  media_type: "image" | "video";
  hasMedia: boolean;
  reactions: number;
  works: number;
};

type GalleryPage = GalleryWindow & {
  offset: number;
  pageSize: number;
  hasNext: boolean;
  coverage: "missing" | "partial" | "complete";
  cards: GalleryCard[];
  personal?: PersonalStatus;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export function galleryMedia(
  app: string,
  id: number,
  window?: GalleryWindow,
  cover = false,
) {
  const params = new URLSearchParams({ app_id: app, artwork: String(id) });
  if (window) {
    params.set("day", window.day);
    params.set("segment", window.segment);
  }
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
      image.addEventListener("load", done, { once: true });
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
  app: string,
  request: <T>(path: string, body?: unknown) => Promise<T>,
  open: (card: GalleryCard, window: GalleryWindow) => void,
): void {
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
  controls.append(dateLabel, segmentLabel, submit);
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
  section.append(controls, personalTools, status, results);
  let generation = 0;
  let clearCovers: (() => void) | undefined;
  let displayedSignals: string | null = null;
  let poll: number | undefined;
  const personalEndpoint = `/api/app-gallery-personal?app_id=${encodeURIComponent(app)}`;

  function openView(): View {
    const choice = viewChoice.value;
    return choice === "followed" || choice === "new" ? choice : "popular";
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

  async function load(
    day: string,
    period: string,
    offset: number,
    snapshot?: string,
  ) {
    const view = openView();
    window.clearTimeout(poll);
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
    status.textContent = "Loading artists…";
    results.setAttribute("aria-busy", "true");
    results.replaceChildren();
    const params = new URLSearchParams({
      app_id: app,
      segment: period,
      offset: String(offset),
    });
    if (day) params.set("day", day);
    if (view !== "popular") params.set("view", view);
    if (snapshot) params.set("generation", snapshot);
    try {
      const data = await request<GalleryPage>(`/api/app-gallery?${params}`);
      if (current !== generation || !section.isConnected) return;
      const selected = { day: data.day, segment: data.segment };
      date.value = data.day;
      segment.value = data.segment;
      if (data.personal) {
        displayedSignals = data.personal.generation;
        updatePersonal(data.personal);
      }
      const coverage = {
        complete: "Archive coverage complete for your allowed ratings.",
        partial: "Archive coverage is partial for your allowed ratings.",
        missing: "No collection coverage recorded for this window.",
      }[data.coverage];
      status.textContent =
        data.personal?.state === "missing"
          ? ""
          : data.cards.length
            ? `Artists ${data.offset + 1}–${data.offset + data.cards.length}. ${coverage}`
            : `No artists match this window and your global filters. ${coverage}`;
      const cards = element("ol");
      const sources = new Map<HTMLElement, string>();
      cards.className = "gallery-cards";
      cards.start = data.offset + 1;
      for (const card of data.cards) {
        const cell = element("li");
        const action = element("button");
        action.type = "button";
        action.className = "gallery-card";
        action.setAttribute("aria-label", `Open artwork by ${card.creator}`);
        const preview = element(
          "span",
          card.media_type === "video" ? "Video" : "Artwork",
        );
        preview.className = "gallery-preview";
        if (card.hasMedia && card.media_type === "image") {
          preview.classList.add("has-cover");
          sources.set(preview, galleryMedia(app, card.id, selected, true));
        }
        preview.setAttribute("aria-hidden", "true");
        const title = element("strong", card.creator);
        const activity = element(
          "span",
          `${card.reactions.toLocaleString()} reactions · ${card.works} ${card.works === 1 ? "work" : "works"}`,
        );
        activity.className = "gallery-activity";
        action.append(preview, title, activity);
        action.addEventListener("click", () => open(card, selected));
        cell.append(action);
        cards.append(cell);
      }
      if (data.cards.length) results.append(cards);
      if (sources.size) clearCovers = watchCovers(section, sources);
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
            data.personal?.generation ?? undefined,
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
      const restart = view !== "popular" && offset > 0;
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
  controls.addEventListener("submit", (event) => {
    event.preventDefault();
    void load(date.value, segment.value, 0);
  });
  // Append the block before dispatching the initial read.
  queueMicrotask(() => void load("", "all", 0));
}
