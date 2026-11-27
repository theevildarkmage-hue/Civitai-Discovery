// An end control is eligible only after actual downward user movement. Merely
// laying out a short result, restoring its scroll offset, or opening a tab
// must not start more reads.
export function watchScrollContinuation(
  control: HTMLElement,
  continueReading: () => void,
): () => void {
  const lifecycle = new AbortController();
  const options = { passive: true, signal: lifecycle.signal };
  const beforeScroll = {
    capture: true,
    passive: false,
    signal: lifecycle.signal,
  };
  let near = false;
  let inputAt = 0;
  let startedAt = 0;

  function input(event: Event) {
    if (!event.isTrusted || event.defaultPrevented) return;
    if (event instanceof WheelEvent && event.deltaY <= 0) return;
    if (
      event instanceof KeyboardEvent &&
      (!["ArrowDown", "PageDown", "End", " "].includes(event.key) ||
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        (event.target instanceof Element &&
          event.target.closest(
            "input,select,textarea,button,video,[contenteditable]",
          )))
    )
      return;
    inputAt = performance.now();
    startedAt = window.scrollY;
  }

  function check() {
    if (
      !near ||
      !inputAt ||
      performance.now() - inputAt > 1500 ||
      window.scrollY <= startedAt ||
      !control.isConnected ||
      document.hidden ||
      control.closest("[hidden]")
    )
      return;
    dispose();
    continueReading();
  }

  const observer = new IntersectionObserver(
    ([entry]) => {
      near = entry?.isIntersecting ?? false;
      check();
    },
    { rootMargin: "0px 0px 220px" },
  );
  observer.observe(control);
  // Sample geometry before a passive wheel can be committed by the compositor.
  window.addEventListener("wheel", input, beforeScroll);
  window.addEventListener("touchmove", input, beforeScroll);
  window.addEventListener("keydown", input, options);
  window.addEventListener("scroll", check, options);

  function dispose() {
    lifecycle.abort();
    observer.disconnect();
  }
  return dispose;
}
