import "./archive-calendar.css";

export type ArchiveSegment = "all" | "morning" | "evening";
type Coverage = "saved" | "partial" | "missing";
type DayCoverage = { day: string } & Record<ArchiveSegment, Coverage>;
export type CalendarData = {
  month: string;
  today: string;
  latest: { day: string; segment: ArchiveSegment } | null;
  days: DayCoverage[];
};
type CalendarSelection = { day: string; segment: ArchiveSegment };

const localeMonth = new Intl.DateTimeFormat(undefined, {
  year: "numeric",
  month: "long",
  timeZone: "UTC",
});
const longDate = new Intl.DateTimeFormat(undefined, {
  dateStyle: "full",
  timeZone: "UTC",
});
const shortDate = new Intl.DateTimeFormat(undefined, {
  month: "short",
  day: "numeric",
  timeZone: "UTC",
});
const weekdays = new Intl.DateTimeFormat(undefined, {
  weekday: "short",
  timeZone: "UTC",
});
const chicago = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/Chicago",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

export function chicagoToday(): string {
  const parts = new Map(
    chicago.formatToParts().map((part) => [part.type, part.value]),
  );
  return `${parts.get("year")}-${parts.get("month")}-${parts.get("day")}`;
}

export function calendarDay(value: unknown): Date | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value))
    return null;
  const date = new Date(value + "T00:00:00Z");
  if (
    !Number.isFinite(date.getTime()) ||
    date.toISOString().slice(0, 10) !== value
  )
    return null;
  return date;
}

function key(date: Date) {
  return date.toISOString().slice(0, 10);
}

export function latestChicagoDay(today = chicagoToday()): string {
  const day = calendarDay(today);
  if (!day) return chicagoToday();
  day.setUTCDate(day.getUTCDate() - 1);
  return key(day);
}

export function coveredPeriod(
  coverage: DayCoverage | undefined,
  preferred: ArchiveSegment,
): ArchiveSegment | undefined {
  const ordered: ArchiveSegment[] = [preferred, "all", "evening", "morning"];
  return ordered.find((segment) => coverage?.[segment] === "saved");
}

function node<K extends keyof HTMLElementTagNameMap>(
  type: K,
  name?: string,
): HTMLElementTagNameMap[K] {
  const el = document.createElement(type);
  if (name) el.textContent = name;
  return el;
}

function button(name: string, action: () => void, label?: string) {
  const control = node("button", name);
  control.type = "button";
  if (label) control.setAttribute("aria-label", label);
  control.addEventListener("click", action);
  return control;
}

const periods: [ArchiveSegment, string][] = [
  ["all", "All day"],
  ["morning", "Morning"],
  ["evening", "Evening"],
];
const marks: Record<Coverage, string> = {
  saved: "Saved",
  partial: "Partially saved",
  missing: "No saved coverage",
};
let calendarId = 0;
const navigation: Record<string, number | undefined> = {
  ArrowLeft: -1,
  ArrowRight: 1,
  ArrowUp: -7,
  ArrowDown: 7,
};

export function archiveCalendar(
  current: () => CalendarSelection,
  choose: (value: CalendarSelection, exact: boolean) => void,
  lookup: (month: string, signal: AbortSignal) => Promise<CalendarData>,
  build?: (value: CalendarSelection, focus: () => HTMLElement) => void,
) {
  const root = node("div");
  root.className = "archive-calendar";
  const trigger = button("", toggle, "Browse archive calendar");
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  const outline = document.createElementNS(svg.namespaceURI, "path");
  outline.setAttribute("d", "M4 5h16v16H4zM8 3v5m8-5v5M4 10h16m-12 5h2m4 0h2");
  svg.append(outline);
  trigger.append(svg);
  trigger.title = "Browse archive calendar";
  trigger.setAttribute("aria-expanded", "false");
  const panel = node("section");
  const id = `archive-calendar-${++calendarId}`;
  panel.id = id;
  panel.className = "archive-calendar-panel";
  panel.setAttribute("aria-label", "Choose gallery date");
  panel.hidden = true;
  trigger.setAttribute("aria-controls", id);
  const monthLabel = node("strong");
  monthLabel.setAttribute("aria-live", "polite");
  const head = node("div");
  head.className = "archive-calendar-head";
  const previous = button("‹", () => step(-1), "Previous month");
  const next = button("›", () => step(1), "Next month");
  const finish = button("×", () => close(true), "Close calendar");
  head.append(monthLabel, previous, next, finish);
  const week = node("div");
  week.className = "archive-calendar-week";
  week.setAttribute("aria-hidden", "true");
  for (let index = 0; index < 7; index++) {
    week.append(
      node("span", weekdays.format(new Date(Date.UTC(2026, 0, 5 + index)))),
    );
  }
  const status = node("p");
  status.className = "archive-calendar-status";
  status.setAttribute("role", "status");
  status.hidden = true;
  const grid = node("div");
  grid.className = "archive-calendar-grid";
  const legend = node("div");
  legend.className = "archive-calendar-legend";
  for (const marker of ["saved", "partial"] as const) {
    const label = node("span", marks[marker]);
    label.dataset.coverage = marker;
    legend.append(label);
  }
  const pickPeriod = node("div");
  pickPeriod.className = "archive-calendar-actions";
  pickPeriod.setAttribute("role", "group");
  pickPeriod.setAttribute("aria-label", "Gallery window");
  const segmentButtons = new Map(
    periods.map(([segment, label]) => [
      segment,
      button(label, () => select({ ...current(), segment }, true)),
    ]),
  );
  pickPeriod.append(...segmentButtons.values());
  const shortcuts = node("div");
  shortcuts.className = "archive-calendar-actions";
  const latest = button("Latest saved", () => {
    if (active?.latest) select(active.latest, true);
  });
  const recent = button("Most recent day", () =>
    select({ ...current(), day: latestChicagoDay(today) }),
  );
  recent.title = "Yesterday in Chicago, the latest finished local day";
  shortcuts.append(latest, recent);
  const setup =
    build &&
    button("Build or rebuild", () => {
      const selected = current();
      if (!selected.day) return;
      close();
      build(selected, () => trigger);
    });
  if (setup) shortcuts.append(setup);
  panel.append(head, week, status, grid, legend, pickPeriod, shortcuts);
  root.append(trigger, panel);

  let today = chicagoToday();
  let shown = latestChicagoDay(today).slice(0, 7);
  const cached = new Map<string, CalendarData>();
  let active: CalendarData | undefined;
  let reading: AbortController | undefined;
  let readingMonth: string | undefined;

  function paintTrigger(): void {
    const selected = calendarDay(current().day);
    trigger.title = selected
      ? `Browse archive calendar (selected ${shortDate.format(selected)})`
      : "Browse archive calendar";
  }

  function paint(): void {
    const first = calendarDay(shown + "-01");
    if (!first) return;
    monthLabel.textContent = localeMonth.format(first);
    previous.disabled = shown <= "2000-01";
    const latestDay = latestChicagoDay(today);
    next.disabled = shown >= latestDay.slice(0, 7);
    latest.disabled = !active?.latest;
    const state = current();
    if (setup) setup.disabled = !state.day;
    const coverage = new Map(active?.days.map((entry) => [entry.day, entry]));
    const beginning = new Date(first);
    beginning.setUTCDate(1 - ((first.getUTCDay() + 6) % 7));
    const focused = document.activeElement;
    const focusDay =
      focused instanceof HTMLButtonElement && grid.contains(focused)
        ? focused.dataset.calendarDay
        : undefined;
    grid.replaceChildren();
    for (let offset = 0; offset < 42; offset++) {
      const date = new Date(beginning);
      date.setUTCDate(beginning.getUTCDate() + offset);
      const day = key(date);
      const data = coverage.get(day);
      const mark = data?.all;
      const label = longDate.format(date);
      const cell = button(
        String(date.getUTCDate()),
        () => select({ day, segment: state.segment }),
        mark
          ? `${label}, ${marks[mark]}`
          : active
            ? `${label}, ${marks.missing}`
            : label,
      );
      cell.dataset.calendarDay = day;
      if (date.getUTCMonth() !== first.getUTCMonth())
        cell.classList.add("outside");
      if (day === state.day) cell.setAttribute("aria-current", "date");
      if (mark) cell.dataset.coverage = mark;
      cell.disabled = day > latestDay || day < "2000-01-01";
      grid.append(cell);
      if (focusDay === day && !cell.disabled) cell.focus();
    }
    for (const [segment, choice] of segmentButtons) {
      choice.setAttribute("aria-pressed", String(segment === state.segment));
      choice.disabled = !state.day;
    }
  }

  async function refresh(focusDate = false) {
    reading?.abort();
    const controller = new AbortController();
    reading = controller;
    const month = shown;
    readingMonth = month;
    active = cached.get(month);
    paint();
    panel.setAttribute("aria-busy", "true");
    status.hidden = false;
    status.textContent = "Checking saved days.";
    try {
      const data = await lookup(month, controller.signal);
      if (controller.signal.aborted || panel.hidden || shown !== data.month)
        return;
      today = data.today;
      cached.delete(month);
      cached.set(month, data);
      while (cached.size > 6) {
        const oldest = cached.keys().next().value;
        if (oldest === undefined) break;
        cached.delete(oldest);
      }
      active = data;
      status.hidden = true;
      paint();
    } catch {
      if (!controller.signal.aborted)
        status.textContent =
          "Saved-day coverage could not refresh. Reopen the calendar to retry.";
    } finally {
      if (reading === controller) {
        reading = undefined;
        readingMonth = undefined;
        panel.setAttribute("aria-busy", "false");
        if (focusDate && !panel.hidden) {
          const selected = grid.querySelector<HTMLButtonElement>(
            '[aria-current="date"]',
          );
          (
            selected ??
            grid.querySelector<HTMLButtonElement>("button:not(:disabled)")
          )?.focus();
        }
      }
    }
  }

  function open(focusDate = false): void {
    today = chicagoToday();
    const last = latestChicagoDay(today);
    shown = (current().day || last).slice(0, 7);
    if (shown > last.slice(0, 7)) shown = last.slice(0, 7);
    if (shown < "2000-01") shown = "2000-01";
    panel.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    void refresh(focusDate);
  }

  function close(restore = false): void {
    if (panel.hidden) return;
    reading?.abort();
    readingMonth = undefined;
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    if (restore) trigger.focus();
  }

  function select(value: CalendarSelection, exact = false): void {
    if (!calendarDay(value.day) || value.day > latestChicagoDay(today)) return;
    close(true);
    choose(value, exact);
  }

  function toggle(): void {
    if (panel.hidden) open();
    else close(true);
  }

  function step(delta: number): void {
    const date = calendarDay(shown + "-01");
    if (!date) return;
    date.setUTCMonth(date.getUTCMonth() + delta);
    const nextMonth = key(date).slice(0, 7);
    if (
      nextMonth < "2000-01" ||
      nextMonth > latestChicagoDay(today).slice(0, 7)
    )
      return;
    shown = nextMonth;
    void refresh();
  }

  function outside(event: PointerEvent): void {
    if (event.target instanceof Node && !root.contains(event.target)) close();
  }

  function refreshOpen(): void {
    if (!panel.hidden && !root.closest("[hidden]") && readingMonth !== shown)
      void refresh();
  }

  function onVisibility(): void {
    if (!document.hidden) refreshOpen();
  }

  root.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !panel.hidden) {
      event.preventDefault();
      close(true);
    } else if (
      event.key === "ArrowDown" &&
      document.activeElement === trigger
    ) {
      event.preventDefault();
      open(true);
    } else if (
      event.target instanceof HTMLButtonElement &&
      grid.contains(event.target)
    ) {
      const delta = navigation[event.key];
      if (typeof delta !== "number") return;
      const index = Array.from(grid.children).indexOf(event.target);
      const candidate = grid.children[index + delta];
      if (candidate instanceof HTMLButtonElement && !candidate.disabled) {
        event.preventDefault();
        candidate.focus();
      }
    }
  });
  document.addEventListener("pointerdown", outside);
  document.addEventListener("visibilitychange", onVisibility);
  window.addEventListener("focus", refreshOpen);
  return {
    root,
    update() {
      paintTrigger();
      if (!panel.hidden) paint();
    },
    clearCoverage() {
      cached.clear();
      active = undefined;
      if (!panel.hidden) void refresh();
    },
    dispose() {
      close();
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("focus", refreshOpen);
    },
  };
}
