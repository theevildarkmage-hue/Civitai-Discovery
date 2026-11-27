import {
  createArtworkMedia,
  mediaWasConfirmedMissing,
  releaseArtworkMedia,
} from "./artwork-media";
import type { ArtistArtwork, ArtworkCarousel } from "./artwork-card";
import "./artwork-action-dialog.css";

export function attachArtworkNavigation(
  dialog: HTMLDialogElement,
  slot: HTMLElement,
  artwork: ArtistArtwork,
  carousel: ArtworkCarousel,
  render: (card: ArtistArtwork) => void,
): () => void {
  const lifetime = new AbortController();
  function create(label: string): HTMLButtonElement {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    return button;
  }
  const previous = create("Newer artwork");
  const next = create("Older artwork");
  const position = document.createElement("span");
  position.setAttribute("role", "status");
  const announce = (nextCard: ArtistArtwork) => {
    previous.hidden = next.hidden = position.hidden = nextCard.works < 2;
    position.textContent = `${nextCard.position ?? 1} of ${nextCard.works}`;
  };
  announce(artwork);
  slot.replaceChildren(previous, next, position);
  let busy = false;
  let direction: "newer" | "older" = "older";
  let missingWhileBusy = false;
  const current = () =>
    dialog.open && slot.isConnected && !lifetime.signal.aborted;
  async function move(requested: "newer" | "older"): Promise<void> {
    if (busy || !current()) return;
    busy = true;
    direction = requested;
    for (const button of [previous, next])
      button.setAttribute("aria-disabled", "true");
    position.textContent = "Checking artwork…";
    const selected = await carousel.move(requested, current);
    if (!current()) return;
    if (selected) {
      render(selected);
      announce(selected);
    } else if (!carousel.connected()) {
      dialog.close();
      carousel.focusReplacement();
    } else {
      position.hidden = false;
      position.textContent = "Artwork navigation is unavailable. Try again.";
      if (previous.hidden) next.hidden = false;
    }
    busy = false;
    for (const button of [previous, next])
      button.removeAttribute("aria-disabled");
    if (missingWhileBusy) {
      missingWhileBusy = false;
      void move(direction);
    }
  }
  const listen = { signal: lifetime.signal };
  const stopMissing = carousel.onMissing(() => {
    if (busy) missingWhileBusy = true;
    else void move(direction);
  });
  previous.addEventListener("click", () => void move("newer"), listen);
  next.addEventListener("click", () => void move("older"), listen);
  dialog.addEventListener(
    "keydown",
    (event) => {
      if (
        !["ArrowLeft", "ArrowRight"].includes(event.key) ||
        event.altKey ||
        event.ctrlKey ||
        event.metaKey ||
        event.shiftKey ||
        event.defaultPrevented
      )
        return;
      if (previous.hidden) return;
      if (
        event.target instanceof Element &&
        event.target.closest(
          'input,textarea,select,video,audio,[contenteditable]:not([contenteditable="false"]),[role=slider],[role=spinbutton],[role=combobox],[role=listbox],[role=menu],[role=tablist],[role=tree],[role=grid]',
        )
      )
        return;
      event.preventDefault();
      void move(event.key === "ArrowLeft" ? "newer" : "older");
    },
    listen,
  );
  return () => {
    stopMissing();
    lifetime.abort();
  };
}

type DetailMedia = {
  kind: "image" | "video";
  creator: string;
  media?: string;
  unavailable?: () => void;
};

export function renderArtworkDetailMedia(
  target: HTMLElement,
  detail: DetailMedia,
): void {
  releaseArtworkMedia(target);
  if (!detail.media) return;
  const source = detail.media;
  const requestedAt = performance.now();
  const media = createArtworkMedia(detail.kind, detail.creator, detail.media);
  if (!media) return;
  media.addEventListener(
    "error",
    () => {
      if (!media.isConnected) return;
      const missing = mediaWasConfirmedMissing(source, requestedAt);
      releaseArtworkMedia(target);
      const message = document.createElement("p");
      message.textContent = "This preview is not available.";
      target.append(message);
      if (missing) detail.unavailable?.();
    },
    { once: true },
  );
  target.append(media);
}

export function openArtworkDialog(
  host: HTMLElement,
  title: string,
  trigger: HTMLElement,
) {
  const dialog = document.createElement("dialog");
  const frame = document.createElement("div");
  const heading = document.createElement("h4");
  const close = document.createElement("button");
  const lifetime = new AbortController();
  const cleanups = new Set<() => void>();
  const detached = new MutationObserver(() => {
    if (!dialog.isConnected) dispose(false);
  });
  dialog.className = "community-dialog";
  dialog.setAttribute("aria-label", title);
  frame.className = "community-detail";
  heading.textContent = title;
  close.type = "button";
  close.textContent = "Close";
  close.addEventListener("click", () => dialog.close(), {
    signal: lifetime.signal,
  });
  frame.append(heading, close);
  dialog.append(frame);
  host.append(dialog);

  function dispose(returnFocus: boolean) {
    detached.disconnect();
    lifetime.abort();
    for (const cleanup of cleanups) cleanup();
    cleanups.clear();
    releaseArtworkMedia(frame);
    dialog.remove();
    if (returnFocus && trigger.isConnected) trigger.focus();
  }

  dialog.addEventListener("close", () => dispose(true), { once: true });
  window.addEventListener("discovery-content-change", () => dialog.close(), {
    signal: lifetime.signal,
  });
  document.addEventListener(
    "visibilitychange",
    () => {
      if (document.hidden) dialog.close();
    },
    { signal: lifetime.signal },
  );
  if (host.parentElement)
    detached.observe(host.parentElement, { childList: true, subtree: true });
  dialog.showModal();
  return {
    dialog,
    frame,
    heading,
    close,
    onDispose: (cleanup: () => void) => cleanups.add(cleanup),
  };
}

export function openArtworkActionDialog(
  host: HTMLElement,
  title: string,
  trigger: HTMLElement,
) {
  const surface = openArtworkDialog(host, title, trigger);
  surface.dialog.classList.add("sdk-artwork-action-dialog");
  const header = document.createElement("div");
  header.className = "sdk-artwork-action-header";
  header.append(surface.heading, surface.close);
  surface.frame.append(header);
  surface.close.focus();
  return surface;
}
