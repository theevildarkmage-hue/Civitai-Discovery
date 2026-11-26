import { createArtworkMedia, releaseArtworkMedia } from "./artwork-media";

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
