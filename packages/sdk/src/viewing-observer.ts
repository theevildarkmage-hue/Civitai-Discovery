// A card counts only after dwelling in view and then scrolling past it by real user input.
const DWELL_MS = 600;
const SCROLLED_PAST_PX = 24;
const INPUT_WINDOW = 3500;

export function watchSeen(
  nodes: Map<HTMLElement, number | (() => number)>,
  save: (ids: number[], leaving: boolean) => Promise<readonly number[]>,
  options: { markCreator?: boolean } = {},
) {
  const entered = new Map<
    HTMLElement,
    { when: number; top: number; id: number }
  >();
  const pending = new Map<number, HTMLElement>();
  const lifecycle = new AbortController();
  let drivenUntil = 0;
  let timer: number | undefined;
  let active = true;

  function work(node: HTMLElement): number | undefined {
    const source = nodes.get(node);
    return typeof source === "function" ? source() : source;
  }

  function intent(event: Event): void {
    if (!event.isTrusted) return;
    if (
      event.defaultPrevented ||
      (event instanceof WheelEvent && (event.deltaY <= 0 || event.ctrlKey))
    ) {
      drivenUntil = 0;
      return;
    }
    if (
      event instanceof KeyboardEvent &&
      (!["ArrowDown", "PageDown", "End", " "].includes(event.key) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.shiftKey ||
        (event.target instanceof Element &&
          event.target.closest(
            "input,select,textarea,button,video,[contenteditable]",
          )))
    )
      return;
    drivenUntil = performance.now() + INPUT_WINDOW;
  }
  const listener = { passive: true, signal: lifecycle.signal };
  window.addEventListener("wheel", intent, listener);
  window.addEventListener("touchmove", intent, listener);
  window.addEventListener("keydown", intent, listener);

  async function flush(leaving = false): Promise<void> {
    const batch = [...pending.entries()].slice(0, 24);
    for (const [id] of batch) pending.delete(id);
    if (!active || !batch.length) return;
    try {
      const accepted = new Set(
        await save(
          batch.map(([id]) => id),
          leaving,
        ),
      );
      if (!active || leaving) return;
      for (const [id, node] of batch) {
        if (accepted.has(id) && work(node) === id) {
          labelSeen(node, true, options.markCreator);
          if (typeof nodes.get(node) !== "function") observer.unobserve(node);
        }
      }
    } catch {
      // Leave the prior state unchanged. The next visit can independently record it.
    } finally {
      if (active && !leaving && pending.size) {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void flush(), 200);
      }
    }
  }

  window.addEventListener(
    "pagehide",
    () => {
      window.clearTimeout(timer);
      // Send only already-observed IDs through the same authenticated operation.
      // Never retry an in-flight write, and leave the browser UI untouched on exit.
      void flush(true);
    },
    listener,
  );

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const node = entry.target as HTMLElement;
        if (!node.isConnected || node.closest("[hidden]") || document.hidden)
          continue;
        const id = work(node);
        if (id === undefined) continue;
        if (
          entry.isIntersecting &&
          entry.intersectionRatio >= 0.5 &&
          !entered.has(node)
        ) {
          entered.set(node, {
            when: performance.now(),
            top: window.scrollY,
            id,
          });
          continue;
        }
        if (entry.isIntersecting) continue;
        const dwell = entered.get(node);
        entered.delete(node);
        const now = performance.now();
        if (
          !dwell ||
          dwell.id !== id ||
          now > drivenUntil ||
          now - dwell.when < DWELL_MS ||
          !entry.boundingClientRect.height ||
          entry.boundingClientRect.bottom > (entry.rootBounds?.top ?? 0) ||
          window.scrollY - dwell.top < SCROLLED_PAST_PX
        )
          continue;
        pending.set(id, node);
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void flush(), 200);
      }
    },
    { threshold: [0, 0.5] },
  );
  // A carousel can change artwork without a fresh intersection. Reset the dwell
  // for that stage rather than attributing a pass to its previous artwork.
  function resetDwell(event: Event) {
    const node = event.currentTarget;
    if (!(node instanceof HTMLElement) || !nodes.has(node)) return;
    entered.delete(node);
    observer.unobserve(node);
    observer.observe(node);
  }

  function observe(node: HTMLElement, resolver: number | (() => number)) {
    if (!active) return;
    observer.observe(node);
    if (typeof resolver === "function") {
      node.addEventListener("discovery-artwork-changed", resetDwell, {
        signal: lifecycle.signal,
      });
    }
    nodes.set(node, resolver);
  }

  function forget(node: HTMLElement) {
    const id = work(node);
    if (id !== undefined && pending.get(id) === node) pending.delete(id);
    nodes.delete(node);
    entered.delete(node);
    node.removeEventListener("discovery-artwork-changed", resetDwell);
    observer.unobserve(node);
  }

  for (const [node, resolver] of nodes) observe(node, resolver);

  return Object.assign(
    (flushBeforeLeaving = false) => {
      if (flushBeforeLeaving) void flush(true);
      active = false;
      observer.disconnect();
      lifecycle.abort();
      window.clearTimeout(timer);
    },
    { observe, forget },
  );
}

export function labelSeen(
  node: HTMLElement,
  artwork = false,
  creator = false,
): void {
  if (artwork) node.closest(".artist-card")?.classList.add("is-seen-artwork");
  if (creator) node.closest(".artist-card")?.classList.add("is-seen-creator");
  if (node.querySelector(".seen-badge")) return;
  const badge = document.createElement("span");
  badge.className = "seen-badge";
  badge.textContent = "Seen";
  node.append(badge);
  const name = node.getAttribute("aria-label");
  if (name) node.setAttribute("aria-label", `${name}, seen`);
  node.closest(".artist-card")?.classList.add("is-seen");
}

export function clearSeen(node: HTMLElement): void {
  const card = node.closest(".artist-card");
  card?.classList.remove("is-seen-artwork");
  if (card?.classList.contains("is-seen-creator")) return;
  if (!node.querySelector(".seen-badge")) return;
  node.querySelector(".seen-badge")?.remove();
  const name = node.getAttribute("aria-label");
  if (name?.endsWith(", seen"))
    node.setAttribute("aria-label", name.slice(0, -6));
  card?.classList.remove("is-seen");
}

export function viewingPreference(
  root: HTMLElement,
  options: { app: string; initial?: "show" | "dim"; allowHide?: boolean },
): HTMLLabelElement {
  const { app, initial = "show", allowHide = true } = options;
  const key = `discovery.viewed-presentation.v1.${app}`;
  const allowed = (
    value: string | null | undefined,
  ): value is "show" | "dim" | "hide" =>
    value === "show" || value === "dim" || (allowHide && value === "hide");
  const label = document.createElement("label");
  label.className = "viewed-control";
  label.textContent = "Previously viewed artwork";
  const select = document.createElement("select");
  for (const [value, title] of [
    ["show", "Show viewed"],
    ["dim", "Dim viewed"],
    ["hide", "Hide viewed"],
  ] as const) {
    if (value === "hide" && !allowHide) continue;
    const option = document.createElement("option");
    option.value = value;
    option.textContent = title;
    select.append(option);
  }
  let choice = root.dataset.viewedPreference;
  if (!allowed(choice)) {
    try {
      const stored = localStorage.getItem(key);
      if (allowed(stored)) choice = stored;
    } catch {
      /* Presentation remains usable if browser storage is unavailable. */
    }
  }
  select.value = allowed(choice) ? choice : initial;
  select.dataset.explicitViewing = allowed(choice) ? "true" : "false";
  root.dataset.viewedPreference = select.value;
  label.append(select);
  select.addEventListener("change", () => {
    if (!allowed(select.value)) return;
    select.dataset.explicitViewing = "true";
    root.dataset.viewedPreference = select.value;
    try {
      localStorage.setItem(key, select.value);
    } catch {
      /* Keep the in-memory choice for this view. */
    }
  });
  return label;
}

export function applyViewingDefault(
  root: HTMLElement,
  label: HTMLLabelElement,
  preference: "show" | "dim",
): void {
  const select = label.querySelector("select");
  if (!select || select.dataset.explicitViewing === "true") return;
  select.value = preference;
  root.dataset.viewedPreference = preference;
}
