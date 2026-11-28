import { confirmAction } from "./action-confirmation";
import { calendarDay, type ArchiveSegment } from "./archive-calendar";
import "./gallery-build.css";

type BuildCoverage = "safe" | "mature" | "all";
export type BuildSelection = {
  day: string;
  segment: ArchiveSegment;
  coverage: BuildCoverage;
};
export type BuildAction = "start" | "stop" | "continue" | "rebuild";
export type BuildStatus = {
  selection: BuildSelection;
  phase: "ready" | "working" | "paused" | "failed" | "complete";
  available: boolean;
  workingElsewhere: boolean;
  rebuilding: boolean;
  expected: number;
  complete: number;
  paused: number;
  pages: number;
  records: number;
  retry_at: number | null;
  problem: string | null;
  estimate: {
    benchmarkRecords: number;
    listingRequests: number;
    lowSeconds: number;
    highSeconds: number;
  };
};
export type BuildTransport = {
  read: (
    selection: BuildSelection,
    signal: AbortSignal,
  ) => Promise<BuildStatus>;
  command: (
    selection: BuildSelection,
    action: BuildAction,
  ) => Promise<BuildStatus>;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

function select<T extends string>(
  name: string,
  choices: readonly [T, string][],
) {
  const label = element("label", name);
  const control = element("select");
  for (const [key, text] of choices) {
    const option = element("option", text);
    option.value = key;
    control.append(option);
  }
  label.append(control);
  return { label, control, value: () => control.value as T };
}

function minutes(seconds: number) {
  return Math.max(1, Math.ceil(seconds / 60));
}

function counted(value: number, noun: string): string {
  return `${value.toLocaleString()} ${noun}${value === 1 ? "" : "s"}`;
}

const displayDate = new Intl.DateTimeFormat(undefined, {
  dateStyle: "long",
  timeZone: "UTC",
});
const dateLabel = (day: string) => {
  const parsed = calendarDay(day);
  return parsed ? displayDate.format(parsed) : day;
};

export function galleryBuildPanel(
  host: HTMLElement,
  transport: BuildTransport,
  finished: (selection: BuildSelection) => void,
  progressChanged?: (state: BuildStatus) => void,
) {
  const root = element("section");
  root.className = "sdk-gallery-build";
  root.setAttribute("aria-label", "Build gallery archive");
  root.hidden = true;
  const title = element("h3", "Build gallery archive");
  const settings = element("div");
  settings.className = "sdk-gallery-build-fields";
  const range = select<ArchiveSegment>("Build period (Chicago)", [
    ["all", "All day (two halves)"],
    ["morning", "Morning"],
    ["evening", "Evening"],
  ]);
  const ratings = select<BuildCoverage>("Build coverage", [
    ["safe", "PG + PG-13"],
    ["mature", "Through R"],
    ["all", "All ratings"],
  ]);
  settings.append(range.label, ratings.label);
  const estimate = element("p");
  estimate.className = "hint";
  const info = element("p");
  info.setAttribute("role", "status");
  const progress = element("progress");
  progress.setAttribute("aria-label", "Completed archive feeds");
  progress.hidden = true;
  const actions = element("div");
  actions.className = "actions";
  const start = element("button", "Build gallery");
  const stop = element("button", "Stop build");
  const rebuild = element("button", "Rebuild selected");
  const retry = element("button", "Retry status");
  const close = element("button", "Hide build setup");
  for (const button of [start, stop, rebuild, retry, close])
    button.type = "button";
  actions.append(start, stop, rebuild, retry, close);
  root.append(title, settings, estimate, progress, info, actions);

  let day = "";
  let current: BuildStatus | undefined;
  let receivedAt = 0;
  let request: AbortController | undefined;
  let timer: number | undefined;
  let revision = 0;
  let pending = false;
  let returnFocus: (() => HTMLElement | null) | undefined;
  let reported = false;

  function selection(): BuildSelection {
    return { day, segment: range.value(), coverage: ratings.value() };
  }

  function paint(state?: BuildStatus) {
    current = state;
    const active = state?.phase === "working";
    const resumable = state?.phase === "paused" || state?.phase === "failed";
    const allowed = !!state && !pending && !state.workingElsewhere;
    range.control.disabled = ratings.control.disabled = !!active || pending;
    close.disabled = !!active || pending;
    stop.hidden = !active;
    stop.disabled = pending;
    start.hidden = !!active || (state?.phase === "complete" && !resumable);
    start.textContent = resumable
      ? state.rebuilding
        ? "Continue rebuild"
        : "Continue building"
      : "Build gallery";
    start.disabled = !allowed;
    rebuild.hidden = !state?.available || !!active || resumable;
    rebuild.disabled = !allowed;
    retry.hidden = true;
    progress.hidden = !state || (!active && !resumable);
    if (!state) {
      estimate.textContent = "";
      return;
    }
    progress.max = Math.max(1, state.expected);
    progress.value = state.complete;
    const summary = `${state.complete} of ${state.expected} feeds complete · ${counted(state.pages, "saved page")} · ${counted(state.records, "artwork record")}.`;
    const historyProblem =
      state.problem === "history-window"
        ? "Civitai did not return a dated listing for this window. Try a newer period. Saved data is kept."
        : state.problem === "listing-rating-unverified"
          ? "Civitai did not confirm the selected rating. Saved data is kept."
          : state.problem === "retired-listing-cursor"
            ? "The saved Civitai cursor was retired. Continue to reopen this period without removing saved artwork."
            : "";
    const lead = state.workingElsewhere
      ? "Another gallery build is running."
      : state.phase === "complete"
        ? "This archive period is ready."
        : state.phase === "paused"
          ? "Build stopped. Continue from the saved checkpoint when ready."
          : state.phase === "failed"
            ? historyProblem ||
              "The provider did not prove complete coverage. Saved data is kept."
            : state.phase === "working"
              ? state.retry_at !== null
                ? state.problem === "capture-volume-unverified"
                  ? "Civitai returned unusually few records for this period. Saved artwork is kept while Discovery waits to verify."
                  : "Waiting for Civitai to respond. The last checkpoint is saved."
                : state.rebuilding
                  ? "Rebuilding in the background. The saved gallery stays available."
                  : "Collecting the selected Chicago periods."
              : "Choose the period and coverage. No collection starts until you ask.";
    const next = `${lead} ${summary}`;
    if (info.textContent !== next) info.textContent = next;
    const planning = state.estimate;
    estimate.textContent = planning.listingRequests
      ? `Planning estimate ${minutes(planning.lowSeconds)}–${minutes(planning.highSeconds)} min. Based on ${planning.benchmarkRecords.toLocaleString()} benchmark records and about ${planning.listingRequests} listing requests. Provider delays and older-date reach vary.`
      : "The selected coverage is already saved.";
  }

  function clear() {
    ++revision;
    request?.abort();
    request = undefined;
    window.clearTimeout(timer);
  }

  function accept(state: BuildStatus, refresh: boolean) {
    const wasCollecting = current?.phase === "working";
    paint(state);
    receivedAt = performance.now();
    progressChanged?.(state);
    if (state.phase === "working") {
      reported = false;
      timer = window.setTimeout(() => void lookup(true), 900);
    } else if (
      state.phase === "complete" &&
      (wasCollecting || refresh) &&
      !reported
    ) {
      reported = true;
      finished(state.selection);
    }
  }

  async function lookup(refresh = false) {
    if (!day || root.hidden || pending || !host.isConnected) return;
    clear();
    const generation = revision;
    const controller = new AbortController();
    request = controller;
    if (!refresh) {
      paint();
      info.textContent = "Checking saved coverage and build estimate.";
    }
    try {
      const result = await transport.read(selection(), controller.signal);
      if (generation === revision && host.isConnected) accept(result, refresh);
    } catch {
      if (generation !== revision || !host.isConnected) return;
      if (!refresh) paint();
      retry.hidden = false;
      info.textContent =
        "Build status could not be read. Retry to check the saved checkpoint.";
    }
  }

  async function command(action: BuildAction, value = selection()) {
    if (pending || root.hidden) return;
    clear();
    const generation = revision;
    pending = true;
    const before = current;
    paint(before);
    try {
      const state = await transport.command(value, action);
      if (generation !== revision || !host.isConnected) return;
      pending = false;
      // A fast command may return complete before the first progress poll.
      accept(state, action !== "stop");
    } catch (error) {
      if (generation !== revision || !host.isConnected) return;
      pending = false;
      paint(before);
      retry.hidden = false;
      info.textContent =
        error instanceof Error ? error.message : "This build action failed.";
      if (action === "rebuild") throw error;
    }
  }

  function hide(restore: boolean) {
    clear();
    pending = false;
    root.hidden = true;
    if (restore) returnFocus?.()?.focus({ preventScroll: true });
  }

  function open(
    next: Pick<BuildSelection, "day" | "segment">,
    animate: boolean,
  ) {
    // A gallery reload can finish while Start or Continue is still in flight.
    // Do not discard that command's reply or its polling lifecycle.
    if (!next.day || pending || current?.phase === "working") return;
    // An automatic repaint of the same gallery must not disable a checkpoint
    // between pointer-down and click. An explicit calendar open still rereads it.
    if (
      !animate &&
      !root.hidden &&
      current &&
      retry.hidden &&
      next.day === day &&
      next.segment === range.value()
    ) {
      // Refresh a stale checkpoint without replacing the live control with
      // a loading state. An explicit command still retires this read.
      if (performance.now() - receivedAt >= 30_000) void lookup(true);
      return;
    }
    clear();
    day = next.day;
    range.control.value = next.segment;
    title.textContent = `Build gallery · ${dateLabel(day)}`;
    reported = false;
    root.hidden = false;
    void lookup();
    if (animate) range.control.focus({ preventScroll: true });
  }

  for (const control of [range.control, ratings.control]) {
    control.addEventListener("change", () => {
      reported = false;
      void lookup();
    });
  }
  retry.addEventListener(
    "click",
    () => void lookup(current?.phase === "working"),
  );
  start.addEventListener(
    "click",
    () =>
      void command(
        current?.phase === "paused" || current?.phase === "failed"
          ? "continue"
          : "start",
      ),
  );
  stop.addEventListener("click", () => void command("stop"));
  close.addEventListener("click", () => hide(true));
  rebuild.addEventListener("click", () => {
    const chosen = selection();
    confirmAction(host, rebuild, {
      title: "Rebuild saved gallery?",
      description: `${dateLabel(chosen.day)} · ${range.control.selectedOptions[0]?.textContent} · ${ratings.control.selectedOptions[0]?.textContent}. Discovery will request these Civitai listings again and merge verified changes. Your saved gallery remains available if the provider stops responding.`,
      confirm: "Confirm rebuild",
      pending: "Starting the rebuild.",
      failure:
        "Rebuild could not start. Your saved gallery has not been changed.",
      apply: () => command("rebuild", chosen),
      fallback: () => (stop.hidden ? range.control : stop),
    });
  });

  return {
    root,
    open(
      selection: Pick<BuildSelection, "day" | "segment">,
      focus?: () => HTMLElement | null,
    ) {
      returnFocus = focus;
      open(selection, !!focus);
    },
    hide: () => {
      if (!pending && current?.phase !== "working") hide(false);
    },
    dispose: () => hide(false),
  };
}
