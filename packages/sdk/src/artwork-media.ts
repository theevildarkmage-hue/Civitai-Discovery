const releaseCallbacks = new WeakMap<HTMLElement, () => void>();

export function onArtworkMediaRelease(
  target: HTMLElement,
  callback: () => void,
): void {
  releaseCallbacks.get(target)?.();
  releaseCallbacks.set(target, callback);
}

export function localMedia(source?: string): string | undefined {
  // Only a shell-issued same-origin path can reach a media element.
  if (!source || !/^\/(?!\/)[^\\\u0000-\u0020]*$/.test(source)) return;
  return source;
}

function responseMarks(
  source: string,
  requestedAt: number,
  marker: string,
): PerformanceServerTiming | undefined {
  if (!localMedia(source) || typeof PerformanceResourceTiming === "undefined")
    return;
  const last = performance
    .getEntriesByName(new URL(source, location.origin).href, "resource")
    .at(-1);
  if (
    last instanceof PerformanceResourceTiming &&
    last.startTime >= requestedAt
  )
    return last.serverTiming?.find(({ name }) => name === marker);
}

export function generatedCoverWasServed(
  source: string,
  requestedAt: number,
): boolean {
  return !!responseMarks(source, requestedAt, "cad-generated-cover");
}

export function mediaWasConfirmedMissing(
  source: string,
  requestedAt: number,
): boolean {
  return !!responseMarks(source, requestedAt, "cad-missing-media");
}

export function pacedCoverDelay(
  source: string,
  requestedAt: number,
): number | undefined {
  const wait = responseMarks(source, requestedAt, "cad-cover-wait")?.duration;
  if (
    typeof wait === "number" &&
    Number.isFinite(wait) &&
    wait >= 100 &&
    wait <= 11_000
  )
    return wait;
}

export function createArtworkMedia(
  kind: "image" | "video",
  creator: string,
  path: string,
): HTMLImageElement | HTMLVideoElement | undefined {
  const source = localMedia(path);
  if (!source) return;
  if (kind === "video") {
    const player = document.createElement("video");
    player.controls = true;
    player.playsInline = true;
    player.preload = "metadata";
    player.setAttribute("aria-label", `Video by ${creator}`);
    player.src = source;
    return player;
  }
  const image = document.createElement("img");
  image.alt = `Artwork by ${creator}`;
  image.src = source;
  return image;
}

export function releaseArtworkMedia(container: HTMLElement): void {
  const dispose = releaseCallbacks.get(container);
  releaseCallbacks.delete(container);
  dispose?.();
  for (const source of container.querySelectorAll("video, img")) {
    if (source instanceof HTMLVideoElement) {
      source.pause();
      source.removeAttribute("src");
      source.load();
    } else source.removeAttribute("src");
  }
  container.replaceChildren();
}
