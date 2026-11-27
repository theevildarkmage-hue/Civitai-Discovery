import { confirmAction } from "../../../packages/sdk/src/action-confirmation";
import { creatorFollowControl } from "../../../packages/sdk/src/creator-follow";

type Reaction = { reaction: string; count: number; percent: number };
type Creator = { id: number; name: string; images: number; following: boolean };
type Insights = {
  partial: boolean;
  reactionSample: number;
  baselineSample: number;
  recentWorks: number;
  topTags: { name: string; images: number }[];
  distinctiveTags: { name: string; lift: number }[];
  styleTags: { name: string; weight: number }[];
  models: { version: number; percent: number }[];
};
type State = {
  available: boolean;
  reactedWorks?: number;
  followedCreators?: number;
  reactedCreators?: number;
  previousImport?: boolean;
  reactionMix?: Reaction[];
  topCreators?: Creator[];
  worthFollowing?: Creator[];
  worthFollowingThreshold?: number;
  personal: { state: string; refreshing: boolean; failed: boolean };
  analysis: { running: boolean; failed: boolean; data: Insights | null };
  canFollow: boolean;
};
type Request = <T>(path: string, body?: unknown) => Promise<T>;

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function button(label: string, run: () => void) {
  const result = node("button", label);
  result.type = "button";
  result.addEventListener("click", run);
  return result;
}

export function renderProfile(
  section: HTMLElement,
  app: string,
  request: Request,
  localReset?: { remove: () => Promise<void>; refreshWorkspace: () => void },
): void {
  const status = node("p");
  status.setAttribute("role", "status");
  const lastReset = node("p");
  lastReset.setAttribute("role", "status");
  lastReset.hidden = true;
  const actions = node("div");
  actions.className = "actions";
  const body = node("div");
  body.className = "profile-body";
  section.append(status, lastReset, actions, body);
  let generation = 0;
  let timer: number | undefined;
  const endpoint = `/api/app-profile?app_id=${encodeURIComponent(app)}`;
  let followScope = {};

  function list(
    heading: string,
    rows: string[],
    empty = "No matching data yet.",
  ): HTMLElement {
    const panel = node("section");
    panel.className = "profile-panel";
    panel.append(node("h5", heading));
    if (!rows.length) panel.append(node("p", empty));
    else {
      const bullets = node("ul");
      for (const line of rows) bullets.append(node("li", line));
      panel.append(bullets);
    }
    return panel;
  }

  function suggestions(state: State): HTMLElement {
    const panel = node("section");
    panel.className = "profile-panel";
    panel.append(
      node("h5", "Worth Following"),
      node(
        "p",
        `Creators with at least ${state.worthFollowingThreshold ?? 10} positively reacted works and not followed at the last import.`,
      ),
    );
    if (!state.worthFollowing?.length)
      panel.append(node("p", "No new creators meet that threshold yet."));
    for (const creator of state.worthFollowing ?? []) {
      const row = node("div");
      row.className = "profile-creator";
      row.append(node("span", `${creator.name} · ${creator.images} works`));
      if (state.canFollow) {
        const control = creatorFollowControl(
          followScope,
          creator.name,
          (desired) =>
            desired === undefined
              ? request(`${endpoint}&follow_creator=${creator.id}`)
              : request(endpoint, {
                  action: "follow",
                  creator: creator.id,
                  desired,
                }),
          (message) => (status.textContent = message),
        );
        control.bind({ creator: creator.id, following: creator.following });
        row.append(control.button);
      }
      panel.append(row);
    }
    return panel;
  }

  async function load(command?: "import" | "analyze"): Promise<void> {
    const current = ++generation;
    window.clearTimeout(timer);
    if (command) {
      for (const action of actions.querySelectorAll("button"))
        action.disabled = true;
    }
    status.textContent = "Reading My Profile.";
    try {
      const state = await request<State>(
        endpoint,
        command ? { action: command } : undefined,
      );
      if (current !== generation || !section.isConnected) return;
      actions.replaceChildren();
      body.replaceChildren();
      status.textContent = state.personal.refreshing
        ? "Importing your follows and reactions from Civitai."
        : state.personal.failed
          ? "Import did not finish. Saved activity was kept."
          : !state.available
            ? "Import your activity to see your reactions, follows, and favorite creators."
            : state.previousImport
              ? "Refresh your import to see the reaction breakdown."
              : state.personal.state === "stale"
                ? "Saved activity may be out of date."
                : "Showing your saved Civitai activity.";
      if (!state.personal.refreshing) {
        actions.append(
          button(
            state.available
              ? "Refresh Civitai activity"
              : "Import Civitai activity",
            () => {
              followScope = {};
              lastReset.hidden = true;
              void load("import");
            },
          ),
        );
      }
      if (localReset) {
        const reset = button("Delete local discovery data", () => {
          confirmAction(section, reset, {
            title: "Delete local discovery data?",
            description:
              "This deletes your imported follows and reactions and saved discovery analysis on this installation. Your archived galleries, viewing progress, sign-in, and data on Civitai will stay as they are.",
            confirm: "Delete local discovery data",
            pending: "Deleting local discovery data…",
            failure:
              "Could not confirm the deletion. Close this dialog and check My Profile before trying again.",
            fallback: () => section.querySelector("[data-profile-reset]"),
            apply: async () => {
              await localReset.remove();
              ++generation;
              followScope = {};
              body.replaceChildren();
              lastReset.textContent = "Local discovery data deleted.";
              lastReset.hidden = false;
              localReset.refreshWorkspace();
            },
          });
        });
        reset.setAttribute("data-profile-reset", "");
        actions.append(reset);
      }
      if (state.available) {
        const stats = node("dl");
        stats.className = "profile-metrics";
        for (const [name, value] of [
          ["Reacted works", state.reactedWorks ?? 0],
          ["Followed creators", state.followedCreators ?? 0],
          ["Creators reacted to", state.reactedCreators ?? 0],
        ] as const) {
          const item = node("div");
          item.append(node("dt", name), node("dd", value.toLocaleString()));
          stats.append(item);
        }
        body.append(stats, suggestions(state));
        const mix = node("section");
        mix.className = "profile-panel";
        mix.append(node("h5", "Reaction mix"));
        if (!state.reactionMix?.length)
          mix.append(node("p", "No reaction breakdown has been imported."));
        for (const reaction of state.reactionMix ?? []) {
          const meter = node("meter");
          meter.min = 0;
          meter.max = 100;
          meter.value = reaction.percent;
          const line = node(
            "label",
            `${reaction.reaction} · ${reaction.count} · ${reaction.percent}%`,
          );
          line.append(meter);
          mix.append(line);
        }
        body.append(
          mix,
          list(
            "Top creators",
            (state.topCreators ?? []).map(
              (creator) => `${creator.name} · ${creator.images} works`,
            ),
          ),
        );
        const analysis = node("section");
        analysis.className = "profile-panel";
        analysis.append(node("h5", "Taste and recent work"));
        if (state.analysis.running)
          analysis.append(
            node("p", "Analyzing recent work and reaction tags."),
          );
        else {
          if (state.analysis.failed)
            analysis.append(node("p", "Analysis did not finish."));
          analysis.append(
            button("Analyze recent work and tags", () => void load("analyze")),
          );
        }
        const evidence = state.analysis.data;
        if (evidence) {
          analysis.append(
            node(
              "p",
              `${evidence.recentWorks} recent works · ${evidence.reactionSample} tagged reactions · ${evidence.baselineSample} baseline works sampled.`,
            ),
          );
          if (evidence.partial)
            analysis.append(
              node(
                "p",
                "Some signals could not be matched. Results are partial.",
              ),
            );
          analysis.append(
            list(
              "Reaction tags",
              evidence.topTags.map(
                (tag) => `${tag.name} · ${tag.images} works`,
              ),
            ),
            list(
              "Distinctive reactions",
              evidence.distinctiveTags.map(
                (tag) => `${tag.name} · ${tag.lift}× baseline`,
              ),
            ),
            list(
              "Recent style",
              evidence.styleTags.map((tag) => tag.name),
            ),
            list(
              "Recent model versions",
              evidence.models.map(
                (item) => `Version ${item.version} · ${item.percent}%`,
              ),
            ),
          );
        }
        body.append(analysis);
      }
      if (state.analysis.running || state.personal.refreshing) {
        timer = window.setTimeout(() => {
          if (section.isConnected && !section.closest("[hidden]")) void load();
        }, 1100);
      }
    } catch {
      if (current !== generation || !section.isConnected) return;
      status.textContent = "My Profile could not be loaded.";
      actions.replaceChildren(button("Try again", () => void load()));
    }
  }

  const refresh = () => {
    if (section.isConnected && !section.closest("[hidden]")) void load();
  };
  window.addEventListener("discovery-content-change", refresh);
  const observer = new MutationObserver(() => {
    if (section.isConnected) return;
    window.clearTimeout(timer);
    window.removeEventListener("discovery-content-change", refresh);
    observer.disconnect();
  });
  queueMicrotask(() => {
    if (section.parentElement)
      observer.observe(section.parentElement, { childList: true });
    void load();
  });
}
