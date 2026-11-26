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
  app: string,
  request: <T>(path: string) => Promise<T>,
  open: (card: GalleryCard, window: GalleryWindow) => void,
): void {
  const controls = element("form");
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
  section.append(controls, status, results);
  let generation = 0;
  let clearCovers: (() => void) | undefined;

  async function load(day: string, period: string, offset: number) {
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
    try {
      const data = await request<GalleryPage>(`/api/app-gallery?${params}`);
      if (current !== generation || !section.isConnected) return;
      const selected = { day: data.day, segment: data.segment };
      date.value = data.day;
      segment.value = data.segment;
      const coverage = {
        complete: "Archive coverage complete for your allowed ratings.",
        partial: "Archive coverage is partial for your allowed ratings.",
        missing: "No collection coverage recorded for this window.",
      }[data.coverage];
      status.textContent = data.cards.length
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
          void load(data.day, data.segment, next);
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
      const retry = element("button", "Try again");
      retry.type = "button";
      retry.addEventListener("click", () => void load(day, period, offset));
      results.append(retry);
    } finally {
      if (current === generation) results.removeAttribute("aria-busy");
    }
  }

  controls.addEventListener("submit", (event) => {
    event.preventDefault();
    void load(date.value, segment.value, 0);
  });
  // Append the block before dispatching the initial read.
  queueMicrotask(() => void load("", "all", 0));
}
