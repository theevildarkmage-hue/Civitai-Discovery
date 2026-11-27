import { confirmAction } from "../../../packages/sdk/src/action-confirmation";
import { creatorFollowControl } from "../../../packages/sdk/src/creator-follow";
import { scopedAccountAction } from "./account-recovery";
import { readingScope } from "./reading-session";
import {
  reactionMix,
  type ReactionMixEntry,
} from "../../../packages/sdk/src/reaction-mix";

type Creator = {
  id: number;
  name: string;
  images: number;
  following: boolean;
  followers?: number;
  followersFresh?: boolean;
};
type Insights = {
  partial: boolean;
  reactionSample: number;
  baselineSample: number;
  recentWorks: number;
  recentReactedWorks: number;
  recentReactionMix: ReactionMixEntry[];
  reactionHistory?: {
    scanned: number;
    tagged: number;
    complete: boolean;
  } | null;
  distinctTags: number;
  topTags: { name: string; images: number; percent: number }[];
  distinctiveTags: { name: string; lift: number; images: number }[];
  styleTags: { name: string; weight: number }[];
  uploadHistory?: {
    covered: boolean;
    oldest: number | null;
    newest: number | null;
    tagged: number;
    distinctTags: number;
    signals: {
      name: string;
      images: number;
      percent: number;
      lift: number | null;
    }[];
  } | null;
  models: {
    version: number;
    percent: number;
    images: number;
    model: number | null;
    modelName: string | null;
    versionName: string | null;
  }[];
};
type State = {
  available: boolean;
  accountName?: string | null;
  completed?: number;
  reactedWorks?: number;
  followedCreators?: number;
  reactedCreators?: number;
  previousImport?: boolean;
  automaticRefresh: boolean | null;
  importProgress: {
    canStop: boolean;
    draining: boolean;
    pages: number;
    works: number;
    follows: number;
  };
  reactionMix?: ReactionMixEntry[];
  topCreators?: Creator[];
  worthFollowing?: Creator[];
  worthFollowingCount?: number;
  worthFollowingThreshold?: number;
  personal: { state: string; refreshing: boolean; failed: boolean };
  analysis: {
    running: boolean;
    draining: boolean;
    stopped: boolean;
    canResume: boolean;
    phase: string | null;
    failed: boolean;
    data: Insights | null;
  };
  canFollow: boolean;
};
type Request = <T>(path: string, body?: unknown) => Promise<T>;
type FollowResult = {
  following: boolean | null;
  followedCreators?: number;
  worthFollowingCount?: number;
};
type Action = "import" | "stop-import" | "analyze" | "stop-analysis";
type Command = { action: Action } | { action: "schedule"; desired: boolean };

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
  platform?: {
    remove: () => Promise<void>;
    refreshWorkspace: () => void;
    addContentSummary: (parent: HTMLElement) => void;
    addCaptureControls: (parent: HTMLElement) => void;
  },
): void {
  const status = node("p");
  status.setAttribute("role", "status");
  const welcome = node("p");
  const savedAt = node("p");
  savedAt.className = "profile-metric-hint";
  savedAt.hidden = true;
  const lastReset = node("p");
  lastReset.setAttribute("role", "status");
  lastReset.hidden = true;
  const actions = node("div");
  actions.className = "actions";
  const autoHelp = node(
    "p",
    "Automatic refresh reads follows and reactions at most once per day after a successful import. It does not change anything on Civitai.",
  );
  autoHelp.hidden = true;
  const body = node("div");
  body.className = "profile-body";
  section.append(welcome, status, savedAt, lastReset, actions, autoHelp);
  platform?.addContentSummary(section);
  platform?.addCaptureControls(section);
  section.append(body);
  let generation = 0;
  let timer: number | undefined;
  let lastKey: string | undefined;
  let activityControl: HTMLButtonElement | undefined;
  let activityIntent: "import" | "stop-import" | undefined;
  let followedMetric: HTMLElement | undefined;
  let worthMetric: HTMLElement | undefined;
  const endpoint = `/api/app-profile?app_id=${encodeURIComponent(app)}`;
  let followScope = {};
  const accountScope = readingScope();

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
    else if (!state.canFollow)
      panel.append(
        node("p", "Following from Discovery requires Civitai follow access."),
      );
    for (const creator of state.worthFollowing ?? []) {
      const row = node("div");
      row.className = "profile-creator";
      renderCreator(row, creator);
      if (state.canFollow) {
        const control = creatorFollowControl(
          followScope,
          creator.name,
          async (desired) => {
            const result =
              desired === undefined
                ? await scopedAccountAction<FollowResult>(
                    endpoint,
                    request,
                    undefined,
                    accountScope,
                    new URLSearchParams({ follow_creator: String(creator.id) }),
                  )
                : await scopedAccountAction<FollowResult>(
                    endpoint,
                    request,
                    { action: "follow", creator: creator.id, desired },
                    accountScope,
                  );
            if (row.isConnected && typeof result.following === "boolean") {
              if (followedMetric && typeof result.followedCreators === "number")
                followedMetric.textContent =
                  result.followedCreators.toLocaleString();
              if (worthMetric && typeof result.worthFollowingCount === "number")
                worthMetric.textContent =
                  result.worthFollowingCount.toLocaleString();
              for (const creatorRow of body.querySelectorAll<HTMLElement>(
                `[data-profile-creator="${creator.id}"]`,
              )) {
                showFollowing(creatorRow, result.following);
              }
            }
            return result;
          },
          (message) => (status.textContent = message),
        );
        control.bind({ creator: creator.id, following: creator.following });
        row.append(control.button);
      }
      panel.append(row);
    }
    return panel;
  }

  function renderCreator(row: HTMLElement, creator: Creator): void {
    row.dataset.profileCreator = String(creator.id);
    const link = node("a", `@${creator.name}`);
    link.href = `https://civitai.red/user/${encodeURIComponent(creator.name)}`;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    const works = `${creator.images.toLocaleString()} ${creator.images === 1 ? "work" : "works"}`;
    const followers =
      typeof creator.followers === "number"
        ? ` · ${creator.followers.toLocaleString()} ${creator.followers === 1 ? "follower" : "followers"}${creator.followersFresh ? "" : " (last known)"}`
        : "";
    row.append(link, node("span", works + followers));
    showFollowing(row, creator.following);
    if (creator.followersFresh && (creator.followers ?? Infinity) < 1000) {
      row.append(node("small", "Emerging"));
    }
  }

  function showFollowing(row: HTMLElement, followed: boolean): void {
    const prior = row.querySelector("[data-profile-follow]");
    if (!followed) prior?.remove();
    else if (!prior) {
      const label = node("small", "Following");
      label.dataset.profileFollow = "";
      row.append(label);
    }
  }

  function topCreators(creators: readonly Creator[]): HTMLElement {
    const panel = node("section");
    panel.className = "profile-panel";
    panel.append(node("h5", "Top creators"));
    if (!creators.length) panel.append(node("p", "No creators recorded yet."));
    for (const creator of creators) {
      const row = node("div");
      row.className = "profile-creator";
      renderCreator(row, creator);
      panel.append(row);
    }
    return panel;
  }

  function showFingerprint(evidence: Insights): HTMLElement {
    const panel = node("section");
    panel.className = "profile-panel";
    panel.append(node("h5", "Your creative fingerprint"));
    const history = evidence.uploadHistory;
    if (history) {
      const works = evidence.recentWorks.toLocaleString();
      panel.append(
        node(
          "p",
          history.covered
            ? `Based on ${works} public ${evidence.recentWorks === 1 ? "upload" : "uploads"} in the selected browsing levels. New scans stop at the first page that overlaps saved history.`
            : `Based on ${works} public ${evidence.recentWorks === 1 ? "upload" : "uploads"} saved so far. Run analysis again to continue the unfinished history scan.`,
        ),
      );
      if (history.oldest !== null && history.newest !== null) {
        const format = new Intl.DateTimeFormat(undefined, {
          dateStyle: "medium",
          timeZone: "UTC",
        });
        panel.append(
          node(
            "p",
            `${format.format(history.oldest)} to ${format.format(history.newest)} (UTC) · ${history.tagged.toLocaleString()} tagged works · ${history.distinctTags.toLocaleString()} distinct tags.`,
          ),
        );
      }
      panel.append(
        node(
          "p",
          "Strong tags recur in at least 10% of uploads and are at least 1.5 times as common as in the comparison sample when baseline evidence exists.",
        ),
        list(
          "Strong visual signals",
          history.signals.map(
            (tag) =>
              `${tag.name} · ${tag.images.toLocaleString()} of ${works} · ${tag.percent}%${tag.lift === null ? "" : ` · ${tag.lift}× baseline`}`,
          ),
          "No tag has enough evidence to be a strong visual signal yet.",
        ),
      );
    } else {
      panel.append(
        list(
          "Recent style",
          evidence.styleTags.map((tag) => tag.name),
        ),
      );
    }
    const models = node("section");
    models.className = "profile-panel";
    models.append(node("h5", "Recent model versions"));
    if (!evidence.models.length)
      models.append(
        node("p", "No model information is available for these works."),
      );
    for (const item of evidence.models) {
      const row = node("div");
      row.className = "profile-creator";
      const name =
        item.modelName &&
        item.versionName &&
        item.modelName !== item.versionName
          ? `${item.modelName} · ${item.versionName}`
          : (item.modelName ?? item.versionName ?? `Version ${item.version}`);
      if (item.model !== null) {
        const link = node("a", name);
        link.href = `https://civitai.red/models/${item.model}?modelVersionId=${item.version}`;
        link.target = "_blank";
        link.rel = "noopener noreferrer";
        row.append(link);
      } else row.append(node("span", name));
      row.append(
        node(
          "span",
          `${item.images.toLocaleString()} ${item.images === 1 ? "work" : "works"} · ${item.percent}%`,
        ),
      );
      models.append(row);
    }
    panel.append(models);
    return panel;
  }

  function command(label: string, action: Action, key: string) {
    const control = button(label, () => {
      if (action === "import") {
        followScope = {};
        lastReset.hidden = true;
      }
      void load({ action });
    });
    control.dataset.profileControl = key;
    return control;
  }

  function showActivity(label?: string, intent?: "import" | "stop-import") {
    if (!label || !intent) {
      activityControl?.remove();
      activityControl = undefined;
      activityIntent = undefined;
      return;
    }
    // An unrelated poll can finish between pointerdown and pointerup. Keep
    // the primary control in place unless its actual command has changed.
    if (
      activityIntent !== intent ||
      activityControl?.parentElement !== actions
    ) {
      activityControl?.remove();
      activityControl = command(label, intent, "import");
      activityIntent = intent;
      actions.prepend(activityControl);
    } else {
      if (activityControl.textContent !== label)
        activityControl.textContent = label;
      activityControl.disabled = false;
    }
  }

  async function load(action?: Command): Promise<void> {
    const current = ++generation;
    const active = document.activeElement;
    const focus =
      active instanceof HTMLElement && section.contains(active)
        ? active.dataset.profileControl
        : undefined;
    window.clearTimeout(timer);
    if (action) {
      for (const control of section.querySelectorAll<
        HTMLButtonElement | HTMLInputElement
      >("[data-profile-control]"))
        control.disabled = true;
    }
    if (!status.textContent) status.textContent = "Reading My Profile.";
    try {
      const state = await request<State>(endpoint, action);
      if (current !== generation || !section.isConnected) return;
      const progress = state.importProgress;
      const busy =
        state.analysis.running ||
        state.analysis.draining ||
        state.personal.refreshing ||
        progress.draining;
      if (busy || state.automaticRefresh) {
        timer = window.setTimeout(
          () => {
            if (section.isConnected && !section.closest("[hidden]"))
              void load();
          },
          busy ? 1100 : 4000,
        );
      }
      const key = JSON.stringify(state);
      if (!action && key === lastKey) return;
      lastKey = key;
      for (const control of Array.from(actions.children)) {
        if (control !== activityControl) control.remove();
      }
      body.replaceChildren();
      followedMetric = undefined;
      worthMetric = undefined;
      welcome.textContent = state.accountName
        ? `Explore what your Civitai activity says about you, @${state.accountName}. Imported activity stays on this installation.`
        : "Explore what your Civitai activity says about you. Imported activity stays on this installation.";
      const completed =
        typeof state.completed === "number"
          ? new Date(state.completed * 1000)
          : null;
      savedAt.hidden = !completed || !Number.isFinite(completed.getTime());
      savedAt.replaceChildren();
      if (completed && !savedAt.hidden) {
        const stamp = node(
          "time",
          new Intl.DateTimeFormat(undefined, {
            dateStyle: "medium",
            timeStyle: "short",
          }).format(completed),
        );
        stamp.dateTime = completed.toISOString();
        savedAt.append("Last successful import ", stamp);
      }
      const statusText = progress.draining
        ? "Stopping the Civitai import. Previously read pages are kept."
        : state.personal.refreshing
          ? "Importing your follows and reactions from Civitai."
          : state.personal.failed
            ? "Import did not finish. Saved activity was kept."
            : progress.pages
              ? "Import paused. Previously read pages are ready to resume."
              : !state.available
                ? "Import your activity to see your reactions, follows, and favorite creators."
                : state.previousImport
                  ? "Refresh your import to see the reaction breakdown."
                  : state.personal.state === "stale"
                    ? "Saved activity may be out of date."
                    : "Showing your saved Civitai activity.";
      if (status.textContent !== statusText) status.textContent = statusText;
      if (progress.canStop) {
        showActivity("Stop import", "stop-import");
      } else if (!state.personal.refreshing && !progress.draining) {
        showActivity(
          progress.pages
            ? "Resume Civitai import"
            : state.available
              ? "Refresh Civitai activity"
              : "Import Civitai activity",
          "import",
        );
      } else {
        showActivity();
      }
      if (platform) {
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
              await platform.remove();
              ++generation;
              followScope = {};
              body.replaceChildren();
              lastReset.textContent = "Local discovery data deleted.";
              lastReset.hidden = false;
              platform.refreshWorkspace();
            },
          });
        });
        reset.setAttribute("data-profile-reset", "");
        reset.dataset.profileControl = "reset";
        actions.append(reset);
      }
      if (state.automaticRefresh !== null) {
        autoHelp.hidden = false;
        const option = node("label");
        option.className = "profile-auto-refresh";
        const checkbox = node("input");
        checkbox.type = "checkbox";
        checkbox.checked = state.automaticRefresh;
        checkbox.dataset.profileControl = "automatic";
        checkbox.addEventListener(
          "change",
          () => void load({ action: "schedule", desired: checkbox.checked }),
        );
        option.append(checkbox, " Automatically refresh Civitai activity");
        actions.append(option);
      } else {
        autoHelp.hidden = true;
      }
      if (progress.pages) {
        body.append(
          node(
            "p",
            `${progress.works.toLocaleString()} reacted ${progress.works === 1 ? "work" : "works"} and ${progress.follows.toLocaleString()} ${progress.follows === 1 ? "follow" : "follows"} read across ${progress.pages.toLocaleString()} ${progress.pages === 1 ? "page" : "pages"}. Saved activity stays in place until the import finishes.`,
          ),
        );
      }
      if (state.available) {
        const stats = node("dl");
        stats.className = "profile-metrics";
        for (const [name, value, hint] of [
          [
            "Reacted works",
            state.reactedWorks ?? 0,
            "Distinct works with a recorded reaction",
          ],
          [
            "Followed creators",
            state.followedCreators ?? 0,
            "From the saved Civitai account activity",
          ],
          [
            "Creators reacted to",
            state.reactedCreators ?? 0,
            "Distinct creators in the import",
          ],
          [
            "Not yet followed",
            state.worthFollowingCount ?? 0,
            `At least ${state.worthFollowingThreshold ?? 10} positively reacted works`,
          ],
        ] as const) {
          const item = node("div");
          const label = node("dt", name);
          label.append(node("small", hint));
          const amount = node("dd", value.toLocaleString());
          if (name === "Followed creators") followedMetric = amount;
          if (name === "Not yet followed") worthMetric = amount;
          item.append(label, amount);
          stats.append(item);
        }
        body.append(stats);
        if (!state.reactedWorks)
          body.append(
            node(
              "p",
              "No reacted works were found. React to artwork on Civitai, then refresh your activity here.",
            ),
          );
        const mix = node("section");
        mix.className = "profile-panel";
        mix.append(node("h5", "Reaction mix"));
        body.append(
          mix,
          suggestions(state),
          topCreators(state.topCreators ?? []),
        );
        mix.append(
          state.previousImport
            ? node("p", "No reaction breakdown has been imported.")
            : reactionMix(state.reactionMix ?? []),
        );
        const analysis = node("section");
        analysis.className = "profile-panel";
        analysis.append(node("h5", "Taste and recent work"));
        if (state.analysis.running) {
          analysis.append(
            node(
              "p",
              state.analysis.phase === "recent"
                ? "Reading recent published work."
                : state.analysis.phase === "baseline"
                  ? "Sampling the Civitai tag baseline."
                  : state.analysis.phase === "models"
                    ? "Reading public model labels."
                    : "Analyzing recent work and reaction tags.",
            ),
            command("Stop analysis", "stop-analysis", "analysis"),
          );
        } else if (state.analysis.draining) {
          analysis.append(node("p", "Stopping analysis."));
        } else {
          if (state.analysis.failed)
            analysis.append(node("p", "Analysis did not finish."));
          if (state.analysis.stopped)
            analysis.append(
              node(
                "p",
                state.analysis.data
                  ? "Analysis stopped. Saved results were kept."
                  : "Analysis stopped. No new results were saved.",
              ),
            );
          analysis.append(
            command(
              state.analysis.canResume
                ? "Resume analysis"
                : state.analysis.stopped
                  ? "Restart analysis"
                  : "Analyze recent work and tags",
              "analyze",
              "analysis",
            ),
          );
        }
        const evidence = state.analysis.data;
        if (evidence) {
          analysis.append(
            node(
              "p",
              `${evidence.recentWorks} recent ${evidence.recentWorks === 1 ? "work" : "works"} · ${evidence.reactionSample} tagged ${evidence.reactionSample === 1 ? "reaction" : "reactions"} · ${evidence.baselineSample} baseline ${evidence.baselineSample === 1 ? "work" : "works"} sampled.`,
            ),
          );
          if (evidence.partial)
            analysis.append(
              node(
                "p",
                "Some signals could not be matched. Results are partial.",
              ),
            );
          if (evidence.reactionHistory) {
            const history = evidence.reactionHistory;
            const coverage = history.complete
              ? "The reacted-work listing reached its end."
              : "Reacted-work history is incomplete. Run analysis again to resume.";
            analysis.append(
              node(
                "p",
                `${coverage} Tags were verified for ${history.tagged.toLocaleString()} of ${history.scanned.toLocaleString()} scanned works. Unavailable tags are not counted as empty.`,
              ),
            );
          }
          analysis.append(
            list(
              `Recent reactions · ${evidence.recentReactedWorks.toLocaleString()} sampled ${evidence.recentReactedWorks === 1 ? "work" : "works"}`,
              evidence.recentReactionMix
                .filter((reaction) => reaction.count > 0)
                .map(
                  (reaction) =>
                    `${reaction.reaction} · ${reaction.count.toLocaleString()} · ${reaction.percent}%`,
                ),
              "No account reactions were returned in this sample.",
            ),
            list(
              `Reaction tags · ${evidence.distinctTags.toLocaleString()} distinct`,
              evidence.topTags.map(
                (tag) =>
                  `${tag.name} · ${tag.images} ${tag.images === 1 ? "work" : "works"} · ${tag.percent}% of ${evidence.reactionHistory ? "scanned reacted works" : "tagged sample"}`,
              ),
            ),
            list(
              "Distinctive reactions",
              evidence.distinctiveTags.map(
                (tag) =>
                  `${tag.name} · ${tag.lift}× baseline · ${tag.images.toLocaleString()} ${tag.images === 1 ? "work" : "works"}`,
              ),
            ),
            showFingerprint(evidence),
          );
        }
        body.append(analysis);
      }
      if (
        focus &&
        (document.activeElement === document.body ||
          document.activeElement === active)
      ) {
        section
          .querySelector<HTMLElement>(`[data-profile-control="${focus}"]`)
          ?.focus({ preventScroll: true });
      }
    } catch {
      if (current !== generation || !section.isConnected) return;
      lastKey = undefined;
      status.textContent = "My Profile could not be loaded.";
      showActivity();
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
