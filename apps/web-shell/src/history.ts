import type {
  ArtworkExclusion,
  ArtworkReactionAction,
  ReactionUpdate,
} from "../../../packages/sdk/src/artwork-card";
import type { CreatorFollowAction } from "../../../packages/sdk/src/creator-follow";
import { mountSuggestionList } from "../../../packages/sdk/src/suggestion-list";
import { viewingPreference } from "../../../packages/sdk/src/viewing-observer";
import { cardMenu, type CardMenuCapabilities } from "./card-menu";
import { mountHistoryCards, type HistoryCard } from "./history-cards";
import { RequestError } from "./request-error";

export type { HistoryCard } from "./history-cards";

type HistoryPage = {
  followed: number;
  prepared: number;
  offset: number;
  pageSize: number;
  hasNext: boolean;
  cards: HistoryCard[];
  personal: {
    state: "missing" | "ready" | "stale";
    refreshing: boolean;
    failed: boolean;
    generation?: string | null;
  };
  running: boolean;
  stopping: boolean;
  stopped: boolean;
  failed: boolean;
  name?: string | null;
  knownCount?: number;
  seenCount?: number;
  complete?: boolean;
  nextAfter?: number | null;
  viewed?: number[];
};

type HistoryCommand = {
  action: "prepare" | "stop" | "import" | "seen";
  artworks?: number[];
};
type Request = <T>(
  path: string,
  body?: unknown,
  options?: { keepalive?: boolean; signal?: AbortSignal },
) => Promise<T>;

type CreatorSuggestion = {
  id: number;
  name: string;
  knownCount: number;
  seenCount: number;
  complete: boolean;
};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function button(label: string, run: () => void) {
  const action = node("button", label);
  action.type = "button";
  action.addEventListener("click", run);
  return action;
}

export function renderHistory(
  section: HTMLElement,
  app: string,
  decorations: boolean,
  request: Request,
  open: (
    card: HistoryCard,
    mark: () => Promise<void>,
    unavailable?: () => void,
    update?: ReactionUpdate,
    exclusion?: ArtworkExclusion,
  ) => void,
  actions: CardMenuCapabilities,
  react?: ArtworkReactionAction,
  follow?: CreatorFollowAction,
  selection?: { creator?: number; update: (creator?: number) => void },
): () => void {
  const menu = cardMenu(
    app,
    (query) => query.set("surface", "history"),
    request,
    actions,
  );
  const status = node("p");
  status.setAttribute("role", "status");
  status.tabIndex = -1;
  const progress = node("progress");
  progress.className = "history-progress";
  progress.setAttribute("aria-label", "Followed creators prepared");
  progress.hidden = true;
  const tools = node("div");
  tools.className = "actions history-tools";
  const cards = node("div");
  const controls = node("div");
  controls.className = "actions";
  const searchArea = node("div");
  searchArea.className = "history-search";
  searchArea.hidden = true;
  const search = node("input");
  search.type = "search";
  search.maxLength = 80;
  const label = node("label", "Find a followed creator");
  label.append(search);
  const suggestions = node("div");
  suggestions.className = "history-suggestions";
  const searchStatus = node("p");
  searchStatus.className = "history-search-status";
  searchArea.append(label, suggestions, searchStatus);
  section.append(status, progress, searchArea, tools, cards, controls);
  let current = 0;
  let timer: number | undefined;
  let mounted:
    { key: string; renderer: ReturnType<typeof mountHistoryCards> } | undefined;
  let read: AbortController | undefined;
  let live = true;
  let activeCreator = selection?.creator;
  const endpoint = `/api/app-history?app_id=${encodeURIComponent(app)}`;

  function historyPath(creator?: number, after?: number): string {
    return (
      endpoint +
      (creator === undefined ? "" : `&creator=${creator}`) +
      (after === undefined ? "" : `&after=${after}`)
    );
  }

  function release() {
    mounted?.renderer.dispose();
    mounted = undefined;
  }

  function selectCreator(creator?: number) {
    if (creator !== activeCreator) release();
    activeCreator = creator;
    selection?.update(creator);
  }

  const searchChoices = mountSuggestionList(
    search,
    suggestions,
    searchStatus,
    async (query, signal) => {
      const data = await request<{ suggestions: CreatorSuggestion[] }>(
        `${endpoint}&search=${encodeURIComponent(query)}`,
        undefined,
        { signal },
      );
      return (data.suggestions ?? []).map((item) => ({
        value: item.id,
        label: item.name,
        description: `${item.seenCount.toLocaleString()} of ${item.knownCount.toLocaleString()}${item.complete ? "" : " so far"} seen`,
      }));
    },
    (creator) => {
      search.blur();
      selectCreator(creator);
      void load().then(() => {
        if (live && activeCreator === creator) status.focus();
      });
    },
    {
      empty: "No followed creator matches under the current filters.",
      failure: "Creator search is unavailable.",
    },
  );

  async function load(
    offset = 0,
    command?: HistoryCommand,
    after?: number,
  ): Promise<void> {
    if (!live) return;
    const generation = ++current;
    const creator = activeCreator;
    const path = historyPath(creator, after);
    read?.abort();
    const controller = command ? undefined : new AbortController();
    read = controller;
    window.clearTimeout(timer);
    if (!mounted) status.textContent = "Reading Time Machine.";
    if (command) {
      for (const action of tools.querySelectorAll("button"))
        action.disabled = true;
    }
    try {
      const page = await request<HistoryPage>(
        `${path}&offset=${offset}`,
        command,
        { signal: controller?.signal },
      );
      if (!live || generation !== current || !section.isConnected) return;
      tools.replaceChildren();
      controls.replaceChildren();
      searchArea.hidden = page.personal.state === "missing";
      progress.hidden =
        searchArea.hidden || creator !== undefined || !page.followed;
      if (!progress.hidden) {
        progress.max = page.followed;
        progress.value = page.prepared;
      }
      if (page.personal.state === "missing") {
        release();
        status.textContent = page.personal.refreshing
          ? "Importing followed creators and reaction history from Civitai."
          : page.personal.failed
            ? "The import did not finish. Try it again."
            : "Import your Civitai activity to find creators you follow.";
        if (!page.personal.refreshing)
          tools.append(
            button(
              "Import Civitai activity",
              () => void load(0, { action: "import" }),
            ),
          );
      } else {
        status.textContent = page.stopping
          ? "Stopping history preparation. Saved history is still here."
          : page.running
            ? `Preparing creator history. ${page.prepared} of ${page.followed} creators prepared.`
            : page.stopped
              ? `History preparation stopped. ${page.prepared} of ${page.followed} creators prepared. Saved history is still here.`
              : page.failed
                ? "Preparation did not finish. Saved history is still here."
                : `${page.prepared} of ${page.followed} creators prepared. ${page.cards.length ? "Oldest unseen work comes first for each creator." : "No work is available under the current filters."}`;
        if (activeCreator !== undefined) {
          status.textContent = page.name
            ? `${page.name} / ${page.seenCount ?? 0} of ${page.knownCount ?? 0} known works seen.`
            : "No work for this creator is available under the current filters.";
          if (page.name && !page.cards.length && page.complete)
            status.textContent += " You’re caught up on this creator.";
          if (page.stopping)
            status.textContent += " Stopping history preparation.";
          else if (page.running) status.textContent += " Loading more work.";
          else if (page.stopped)
            status.textContent += " History preparation stopped.";
          if (page.failed)
            status.textContent += " Loading more work did not finish.";
          tools.append(
            button("Back to the Time Machine walk", () => {
              selectCreator();
              void load();
            }),
          );
          if (!page.complete && !page.running)
            tools.append(
              button(
                "Load more creator work",
                () => void load(0, { action: "prepare" }, after),
              ),
            );
        } else if (!page.running) {
          tools.append(
            button(
              "Prepare history",
              () => void load(0, { action: "prepare" }),
            ),
          );
          tools.append(button("Reload history", () => void load()));
        }
        if (page.running && !page.stopping)
          tools.append(
            button(
              "Stop history preparation",
              () => void load(offset, { action: "stop" }, after),
            ),
          );
        tools.append(viewingPreference(section, { app, initial: "dim" }));
        const key = `${path}&offset=${offset}:${page.personal.generation ?? ""}`;
        if (mounted?.key !== key) {
          release();
          const renderer: ReturnType<typeof mountHistoryCards> =
            mountHistoryCards(
              section,
              cards,
              app,
              (card) => ({
                openLabel:
                  creator === undefined
                    ? `Open oldest unseen work by ${card.creator}`
                    : `Open artwork ${card.id} by ${card.creator}`,
                autoPlay: true,
                react,
                follow,
                media: (id, cover) =>
                  `/api/app-media?${new URLSearchParams({ app_id: app, artwork: String(id), history: "true", cover: String(cover) })}`,
                poster: (id) =>
                  `/api/app-media?${new URLSearchParams({ app_id: app, artwork: String(id), history: "true", poster: "true" })}`,
                menu,
                focusFallback: status,
                open: (
                  _artwork,
                  _trigger,
                  _carousel,
                  update,
                  unavailable,
                  exclusion,
                ) =>
                  open(
                    card,
                    async () => {
                      await request(historyPath(creator), {
                        action: "seen",
                        artworks: [card.id],
                      });
                      if (mounted?.renderer === renderer)
                        await load(offset, undefined, after);
                    },
                    unavailable,
                    update,
                    exclusion,
                  ),
              }),
              async (artworks, leaving) =>
                (
                  await request<HistoryPage>(
                    historyPath(creator),
                    { action: "seen", artworks },
                    { keepalive: leaving },
                  )
                ).viewed ?? [],
              (reason) => {
                if (reason === "filtered") {
                  status.textContent =
                    "An artwork no longer matches your content controls.";
                  return;
                }
                queueMicrotask(() => {
                  if (
                    mounted?.renderer === renderer &&
                    live &&
                    !section.closest("[hidden]")
                  )
                    void load(offset, undefined, after);
                });
              },
              decorations ? request : undefined,
            );
          mounted = { key, renderer };
        }
        mounted.renderer.paint(page.cards, status);
        if (activeCreator !== undefined) {
          if (after !== undefined)
            controls.append(
              button("Start at saved position", () => void load()),
            );
          if (page.nextAfter !== null && page.nextAfter !== undefined) {
            const next = page.nextAfter;
            controls.append(
              button("Next works", () => void load(0, undefined, next)),
            );
          }
        } else {
          if (page.offset > 0)
            controls.append(
              button(
                "Previous page",
                () => void load(Math.max(0, page.offset - page.pageSize)),
              ),
            );
          if (page.hasNext)
            controls.append(
              button("Next page", () => void load(page.offset + page.pageSize)),
            );
        }
      }
      if (page.running || page.personal.refreshing) {
        timer = window.setTimeout(() => {
          if (section.isConnected && !section.closest("[hidden]"))
            void load(offset, undefined, after);
        }, 1200);
      }
    } catch (error) {
      if (!live || generation !== current || !section.isConnected) return;
      if (
        !command &&
        activeCreator !== undefined &&
        error instanceof RequestError &&
        error.code === "history-creator-unavailable"
      ) {
        selectCreator();
        await load();
        return;
      }
      status.textContent = "Time Machine could not be loaded.";
      tools.replaceChildren(
        button("Try again", () => void load(offset, undefined, after)),
      );
    } finally {
      if (read === controller) read = undefined;
    }
  }

  const refresh = () => {
    release();
    searchChoices.reset();
    if (live && section.isConnected && !section.closest("[hidden]")) {
      void load();
    }
  };
  window.addEventListener("discovery-content-change", refresh);
  function dispose() {
    if (!live) return;
    live = false;
    read?.abort();
    release();
    window.clearTimeout(timer);
    searchChoices.dispose();
    window.removeEventListener("discovery-content-change", refresh);
    observer.disconnect();
  }
  const observer = new MutationObserver(() => {
    if (!section.isConnected) dispose();
  });
  queueMicrotask(() => {
    if (section.parentElement)
      observer.observe(section.parentElement, { childList: true });
    void load();
  });
  return dispose;
}
