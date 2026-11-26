// A card counts only after dwelling in view and then scrolling past it by real user input.
const DWELL_MS = 650;
const INPUT_WINDOW = 3500;

export function watchSeen(
  nodes: Map<HTMLElement, number>,
  save: (ids: number[]) => Promise<unknown>,
): () => void {
  if (!nodes.size) return () => undefined;
  const entered = new Map<HTMLElement, { when: number; top: number }>();
  const pending = new Map<number, HTMLElement>();
  const lifecycle = new AbortController();
  let drivenUntil = 0;
  let timer: number | undefined;
  let active = true;

  function intent(event: Event): void {
    if (!event.isTrusted) return;
    if (
      event instanceof KeyboardEvent &&
      (!["ArrowDown", "PageDown", "End", " "].includes(event.key) ||
        (event.target instanceof Element &&
          event.target.closest(
            "input,select,textarea,button,[contenteditable]",
          )))
    )
      return;
    drivenUntil = performance.now() + INPUT_WINDOW;
  }
  const listener = { passive: true, signal: lifecycle.signal };
  window.addEventListener("wheel", intent, listener);
  window.addEventListener("touchmove", intent, listener);
  window.addEventListener("keydown", intent, listener);

  async function flush(): Promise<void> {
    const batch = [...pending.entries()].slice(0, 24);
    for (const [id] of batch) pending.delete(id);
    if (!active || !batch.length) return;
    try {
      await save(batch.map(([id]) => id));
      if (!active) return;
      for (const [, node] of batch) labelSeen(node);
    } catch {
      // Leave the prior state unchanged. The next visit can independently record it.
    } finally {
      if (active && pending.size) {
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void flush(), 200);
      }
    }
  }

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        const node = entry.target as HTMLElement;
        if (!node.isConnected || node.closest("[hidden]") || document.hidden)
          continue;
        const id = nodes.get(node);
        if (id === undefined) continue;
        if (
          entry.isIntersecting &&
          entry.intersectionRatio >= 0.5 &&
          !entered.has(node)
        ) {
          entered.set(node, { when: performance.now(), top: window.scrollY });
          continue;
        }
        if (entry.isIntersecting) continue;
        const dwell = entered.get(node);
        entered.delete(node);
        const now = performance.now();
        if (
          !dwell ||
          now > drivenUntil ||
          now - dwell.when < DWELL_MS ||
          entry.boundingClientRect.bottom > 0 ||
          window.scrollY <= dwell.top
        )
          continue;
        pending.set(id, node);
        observer.unobserve(node);
        window.clearTimeout(timer);
        timer = window.setTimeout(() => void flush(), 200);
      }
    },
    { threshold: [0, 0.5] },
  );
  for (const node of nodes.keys()) observer.observe(node);
  return () => {
    active = false;
    observer.disconnect();
    lifecycle.abort();
    window.clearTimeout(timer);
  };
}

export function labelSeen(node: HTMLElement): void {
  if (node.querySelector(".seen-badge")) return;
  const badge = document.createElement("span");
  badge.className = "seen-badge";
  badge.textContent = "Seen";
  node.append(badge);
  const name = node.getAttribute("aria-label");
  if (name) node.setAttribute("aria-label", `${name}, seen`);
}
