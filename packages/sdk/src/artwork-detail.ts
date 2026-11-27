import {
  createArtworkMedia,
  localMedia,
  mediaWasConfirmedMissing,
  onArtworkMediaRelease,
  releaseArtworkMedia,
} from "./artwork-media";
import type { ArtistArtwork, ArtworkCarousel } from "./artwork-card";
import { detailVideoMuted } from "./artwork-appearance";
import { createVideoFeedback } from "./video-feedback";
import { VideoPlayback } from "./video-playback";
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
  autoVideo?: boolean;
  poster?: string;
  unavailable?: () => void;
  preview?: { ready: () => void; failed: () => void };
};

export function renderArtworkDetailMedia(
  target: HTMLElement,
  detail: DetailMedia,
): void {
  releaseArtworkMedia(target);
  const source = localMedia(detail.media);
  if (!source) return;
  if (detail.kind === "video" && detail.autoVideo) {
    mountDetailVideo(target, source, detail);
    return;
  }
  const requestedAt = performance.now();
  const media = createArtworkMedia(detail.kind, detail.creator, source);
  if (!media) return;
  const preview = detail.preview;
  if (preview) {
    const controller = new AbortController();
    const deadline = window.setTimeout(() => {
      if (media.isConnected) preview.failed();
    }, 12_000);
    onArtworkMediaRelease(target, () => {
      window.clearTimeout(deadline);
      controller.abort();
    });
    const ready = () => {
      if (!media.isConnected || controller.signal.aborted) return;
      window.clearTimeout(deadline);
      preview.ready();
    };
    if (media instanceof HTMLImageElement) {
      media.addEventListener(
        "load",
        () => {
          void media
            .decode()
            .then(() => {
              if (media.naturalWidth) ready();
            })
            .catch(() => {
              if (media.isConnected) preview.failed();
            });
        },
        { once: true, signal: controller.signal },
      );
    } else {
      media.preload = "auto";
      media.addEventListener(
        "loadeddata",
        () => {
          if (media.videoWidth) ready();
        },
        { once: true, signal: controller.signal },
      );
    }
  }
  media.addEventListener(
    "error",
    () => {
      if (!media.isConnected) return;
      const missing = mediaWasConfirmedMissing(source, requestedAt);
      releaseArtworkMedia(target);
      if (preview) preview.failed();
      else {
        const message = document.createElement("p");
        message.textContent = "This preview is not available.";
        target.append(message);
      }
      if (missing) detail.unavailable?.();
    },
    { once: true },
  );
  target.append(media);
}

function mountDetailVideo(
  target: HTMLElement,
  source: string,
  detail: DetailMedia,
): void {
  const feedback = createVideoFeedback(target, "detail", (result) => {
    if (result.action === "Play video") playback.start();
    else playback.retry();
  });
  const playback = new VideoPlayback({
    source,
    inline: false,
    muted: detailVideoMuted(),
    eligible: () =>
      !document.hidden &&
      target.isConnected &&
      target.closest("dialog")?.open === true,
    mount: (player) => {
      player.controls = true;
      player.setAttribute("aria-label", `Video by ${detail.creator}`);
      const poster = localMedia(detail.poster);
      if (poster) player.poster = poster;
      target.prepend(player);
    },
    render: (status) => feedback.update(status),
    unavailable: detail.unavailable,
  });
  onArtworkMediaRelease(target, () => {
    playback.dispose();
    feedback.dispose();
  });
  queueMicrotask(() => playback.start());
}

export function openArtworkDialog(
  host: HTMLElement,
  title: string,
  trigger: HTMLElement,
  focusFallback?: () => void,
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
  frame.className = "community-detail sdk-artwork-viewer";
  heading.textContent = title;
  heading.setAttribute("data-viewer-title", "");
  close.type = "button";
  close.textContent = "Close";
  close.setAttribute("data-viewer-close", "");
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
    if (returnFocus) {
      if (trigger.isConnected) trigger.focus();
      else focusFallback?.();
    }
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
