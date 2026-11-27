import { watchScrollContinuation } from "./scroll-continuation";

export function appendOnApproach(
  root: HTMLElement,
  append: (signal: AbortSignal) => Promise<{ more: boolean; done?: string }>,
  recovery: (error: unknown) => (() => void) | undefined,
) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = "Load more artists";
  const notice = document.createElement("p");
  notice.setAttribute("role", "status");
  notice.tabIndex = -1;
  const frame = document.createElement("div");
  frame.className = "actions gallery-continuation";
  frame.append(button, notice);
  root.append(frame);
  let observer: (() => void) | undefined;
  let request: AbortController | undefined;
  let current = true;
  let canAppend = true;
  let stalled = false;
  let restart: (() => void) | undefined;

  function startObserving() {
    observer?.();
    if (!current || !canAppend || stalled) return;
    observer = watchScrollContinuation(frame, () => void load());
  }

  async function load() {
    if (!current || !canAppend || request) return;
    if (restart) return restart();
    observer?.();
    observer = undefined;
    stalled = false;
    const operation = new AbortController();
    request = operation;
    const hadFocus = document.activeElement === button;
    button.disabled = true;
    notice.textContent = "Loading more artists…";
    try {
      const { more, done } = await append(operation.signal);
      if (!current || request !== operation) return;
      canAppend = more;
      button.hidden = !more;
      button.textContent = "Load more artists";
      notice.textContent = more
        ? ""
        : (done ?? "You\u2019re caught up for this view.");
      if (!more && hadFocus && document.activeElement === document.body)
        notice.focus({ preventScroll: true });
    } catch (error) {
      if (!current || request !== operation || operation.signal.aborted) return;
      stalled = true;
      restart = recovery(error);
      button.textContent = restart
        ? "Refresh gallery"
        : "Retry loading artists";
      notice.textContent =
        error instanceof Error
          ? error.message
          : "This page could not be loaded.";
    } finally {
      if (current && request === operation) {
        request = undefined;
        button.disabled = false;
        startObserving();
      }
    }
  }

  button.addEventListener("click", () => void load());
  startObserving();
  return () => {
    current = false;
    observer?.();
    request?.abort();
    frame.remove();
  };
}
