import "./capture-schedule.css";

export type CaptureValues = {
  enabled: boolean;
  hours: 12 | 24;
  coverage: "safe" | "mature" | "all";
  minute: number | null;
};

type ReadyCapture = {
  available: true;
  revision: number;
  values: CaptureValues;
  nextRunAt: number | null;
  lastScheduledAt: number | null;
  scheduleAvailable: boolean;
  workerState?: "not-started" | "running" | "recovering" | "stopped";
  active: boolean;
  sessionPaused: boolean;
  pending: number;
  paused: number;
  pages: number;
  retryAt: number | null;
};
export type CaptureState = ReadyCapture | { available: false };

function node<K extends keyof HTMLElementTagNameMap>(
  type: K,
  text = "",
): HTMLElementTagNameMap[K] {
  const element = document.createElement(type);
  element.textContent = text;
  return element;
}

function choose(options: readonly [string, string][]) {
  const select = node("select");
  for (const [key, name] of options) {
    const option = node("option", name);
    option.value = key;
    select.append(option);
  }
  return select;
}

function button(text: string, action: () => void) {
  const element = node("button", text);
  element.type = "button";
  element.addEventListener("click", action);
  return element;
}

export function captureFields(prefix = "collection") {
  const root = node("div");
  root.className = "capture-fields";
  const enabled = node("input");
  enabled.type = "checkbox";
  const interval = choose([
    ["12", "Every 12 hours"],
    ["24", "Every 24 hours"],
  ]);
  const coverage = choose([
    ["safe", "PG + PG-13"],
    ["mature", "Through R"],
    ["all", "All ratings"],
  ]);
  const time = node("input");
  time.type = "time";
  time.step = "60";
  let editable = true;
  const spread = button("Use a spread-out time", () => {
    time.value = "";
    spread.disabled = true;
    time.focus();
  });
  time.addEventListener(
    "input",
    () => (spread.disabled = !editable || !time.value),
  );
  const control = node("label");
  enabled.id = `${prefix}-enabled`;
  control.className = "capture-opt-in";
  control.append(enabled, "Collect automatically");
  function field(text: string, input: HTMLInputElement | HTMLSelectElement) {
    const label = node("label", text);
    label.append(input);
    return label;
  }
  interval.id = `${prefix}-interval`;
  coverage.id = `${prefix}-coverage`;
  time.id = `${prefix}-time`;
  root.append(
    control,
    field("Collection interval", interval),
    field("Collection ratings", coverage),
    field("Time of day to collect (Chicago)", time),
    spread,
  );
  spread.disabled = true;
  return {
    root,
    setEditable(value: boolean) {
      editable = value;
      for (const field of [enabled, interval, coverage, time])
        field.disabled = !value;
      spread.disabled = !value || !time.value;
    },
    apply(values: CaptureValues) {
      enabled.checked = values.enabled;
      interval.value = String(values.hours);
      coverage.value = values.coverage;
      time.value =
        values.minute === null
          ? ""
          : `${String(Math.floor(values.minute / 60)).padStart(2, "0")}:${String(values.minute % 60).padStart(2, "0")}`;
      spread.disabled = !editable || values.minute === null;
    },
    values(): CaptureValues {
      const coverageValue = coverage.value;
      if (
        coverageValue !== "safe" &&
        coverageValue !== "mature" &&
        coverageValue !== "all"
      )
        throw new Error("Choose a collection rating.");
      const hours = interval.value === "12" ? 12 : 24;
      const [hour, minute] = time.value.split(":").map(Number);
      return {
        enabled: enabled.checked,
        hours,
        coverage: coverageValue,
        minute: time.value ? 60 * (hour ?? 0) + (minute ?? 0) : null,
      };
    },
  };
}

function chicago(stamp: number): string {
  return new Intl.DateTimeFormat(undefined, {
    timeZone: "America/Chicago",
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  }).format(stamp * 1000);
}

type CaptureBroker = {
  load: () => Promise<CaptureState>;
  save: (revision: number, values: CaptureValues) => Promise<CaptureState>;
  run: () => Promise<void>;
  updated: () => void;
  storage: () => void;
  diagnostics: () => void;
};

export function addCapturePanel(
  parent: HTMLElement,
  broker: CaptureBroker,
): void {
  const panel = node("section");
  panel.className = "profile-panel profile-capture-panel";
  panel.setAttribute("aria-label", "Archive collection");
  panel.hidden = true;
  const form = node("form");
  const fields = captureFields("profile-collection");
  const status = node("p");
  status.setAttribute("role", "status");
  const feedback = node("p");
  feedback.setAttribute("aria-live", "polite");
  const save = node("button", "Save capture settings");
  save.type = "submit";
  const run = button("Collect now", () => void collect());
  const controls = node("div");
  controls.className = "actions";
  controls.append(
    save,
    run,
    button("Open Storage", broker.storage),
    button("Open Diagnostics", broker.diagnostics),
  );
  form.append(fields.root, controls);
  panel.append(
    node("h5", "Archive collection"),
    node(
      "p",
      "Keep recently finished Chicago periods in this installation. Capture ratings and browsing levels are independent.",
    ),
    form,
    status,
    feedback,
  );
  parent.append(panel);

  let state: ReadyCapture | undefined;
  let writing = false;
  let timer: number | undefined;
  function draw(data: CaptureState, apply: boolean): void {
    if (!panel.isConnected) return;
    panel.hidden = !data.available;
    if (!data.available) return;
    state = data;
    if (apply) fields.apply(data.values);
    const timing =
      data.workerState === "stopped"
        ? "The collection worker stopped. Restart Discovery to resume saved checkpoints."
        : data.workerState === "recovering"
          ? "The collection worker is recovering. Saved checkpoints will resume automatically."
          : data.sessionPaused
            ? "Collection is paused for this session. Collect now resumes the selected coverage."
            : !data.scheduleAvailable
              ? "Automatic scheduling is unavailable. Collect now is still available."
              : !data.values.enabled
                ? "Automatic collection is off."
                : data.nextRunAt !== null
                  ? `Next collection check ${chicago(data.nextRunAt)}.`
                  : "No scheduled run is currently available.";
    const progress = data.active
      ? "Collecting archive metadata."
      : data.retryAt !== null
        ? `Provider retry is due ${chicago(data.retryAt)}.`
        : data.pending
          ? `${data.pending.toLocaleString()} ${data.pending === 1 ? "feed checkpoint is" : "feed checkpoints are"} queued or incomplete.`
          : "No feed checkpoints are waiting.";
    const message = `${timing} ${progress} ${data.pages.toLocaleString()} pages saved for pending feeds. ${data.paused.toLocaleString()} feeds paused.`;
    if (status.textContent !== message) status.textContent = message;
    run.disabled = writing || data.active || data.workerState === "stopped";
    window.clearTimeout(timer);
    if (data.active || data.pending || data.values.enabled)
      timer = window.setTimeout(
        () => void load(false),
        data.active ? 900 : 4000,
      );
  }

  async function load(initial: boolean): Promise<void> {
    if (!panel.isConnected || writing) return;
    try {
      draw(await broker.load(), initial);
    } catch {
      if (!panel.hidden) {
        status.textContent = "Current capture progress is unavailable.";
      }
    }
  }

  async function collect(): Promise<void> {
    if (writing) return;
    writing = true;
    run.disabled = true;
    try {
      await broker.run();
      feedback.textContent =
        "Collection requested. Saved checkpoints stay available.";
    } catch {
      feedback.textContent =
        "Could not request collection. Check Storage before retrying.";
    } finally {
      writing = false;
      run.disabled = false;
      await load(false);
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (writing || !state) return;
    writing = true;
    save.disabled = true;
    try {
      const saved = await broker.save(state.revision, fields.values());
      draw(saved, true);
      feedback.textContent = "Capture settings saved.";
      broker.updated();
    } catch (error) {
      feedback.textContent =
        error instanceof Error
          ? error.message
          : "Capture settings could not be saved.";
    } finally {
      writing = false;
      save.disabled = false;
      run.disabled = Boolean(state?.active);
    }
  });
  queueMicrotask(() => void load(true));
}
