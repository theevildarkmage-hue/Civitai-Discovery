import { createArtworkMedia, releaseArtworkMedia } from "./artwork-media";
import type { ArtistArtwork, ArtworkCarousel } from "./artwork-card";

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
    position.textContent = `${nextCard.position ?? 1} of ${nextCard.works}`;
  };
  announce(artwork);
  slot.replaceChildren(previous, next, position);
  let busy = false;
  const current = () =>
    dialog.open && slot.isConnected && !lifetime.signal.aborted;
  async function move(direction: "newer" | "older"): Promise<void> {
    if (busy || !current()) return;
    busy = true;
    for (const button of [previous, next])
      button.setAttribute("aria-disabled", "true");
    position.textContent = "Checking artwork…";
    const selected = await carousel.move(direction, current);
    if (!current()) return;
    if (selected) {
      render(selected);
      announce(selected);
    } else
      position.textContent = "Artwork navigation is unavailable. Try again.";
    busy = false;
    for (const button of [previous, next])
      button.removeAttribute("aria-disabled");
  }
  const listen = { signal: lifetime.signal };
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
  return () => lifetime.abort();
}

type DetailMedia = {
  kind: "image" | "video";
  creator: string;
  media?: string;
};

export function renderArtworkDetailMedia(
  target: HTMLElement,
  detail: DetailMedia,
): void {
  releaseArtworkMedia(target);
  if (!detail.media) return;
  const media = createArtworkMedia(detail.kind, detail.creator, detail.media);
  if (!media) return;
  media.addEventListener(
    "error",
    () => {
      if (!media.isConnected) return;
      releaseArtworkMedia(target);
      const message = document.createElement("p");
      message.textContent = "This preview is not available.";
      target.append(message);
    },
    { once: true },
  );
  target.append(media);
}

export function openArtworkDialog(
  host: HTMLElement,
  title: string,
  trigger: HTMLButtonElement,
) {
  const dialog = document.createElement("dialog");
  const frame = document.createElement("div");
  const heading = document.createElement("h4");
  const close = document.createElement("button");
  const lifetime = new AbortController();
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
  return { dialog, frame };
}
