import { localMedia, mediaWasConfirmedMissing } from "./artwork-media";
import { VideoVisibility } from "./video-visibility";

type Visual = {
  stage: HTMLElement;
  preview: HTMLElement;
  button: HTMLButtonElement;
  source: string;
  unavailable?: () => void;
};

/** The shared inline lane. The currently authorized video is the only active player. */
export class ArtworkVideoDeck {
  private active?: {
    stage: HTMLElement;
    player: HTMLVideoElement;
    button: HTMLButtonElement;
    manual: boolean;
    listeners: AbortController;
  };
  private readonly listeners = new AbortController();
  private readonly visibility: VideoVisibility;
  private readonly lifetime = new MutationObserver(() => {
    if (!this.section.isConnected) this.dispose();
  });

  constructor(
    private readonly section: HTMLElement,
    occluder?: HTMLElement,
  ) {
    this.visibility = new VideoVisibility(
      section,
      () => this.active,
      () => this.stop(),
      occluder,
    );
    document.addEventListener(
      "visibilitychange",
      () => {
        if (document.hidden) this.stop();
      },
      { signal: this.listeners.signal },
    );
    window.addEventListener("discovery-content-change", () => this.stop(), {
      signal: this.listeners.signal,
    });
    const watch = () => {
      if (section.parentElement)
        this.lifetime.observe(section.parentElement, { childList: true });
      else this.dispose();
    };
    if (section.parentElement) watch();
    else queueMicrotask(watch);
  }

  offer(stage: HTMLElement, visual?: Visual): void {
    this.stop(stage);
    this.visibility.offer(
      stage,
      visual ? () => this.start(visual, false) : undefined,
    );
  }

  toggle(visual: Visual): void {
    if (this.active?.stage === visual.stage) {
      this.visibility.pause(visual.stage);
      this.stop(visual.stage);
    } else this.start(visual, true);
  }

  private start(visual: Visual, manual: boolean): void {
    const { stage, preview, button, unavailable } = visual;
    const source = localMedia(visual.source);
    if (!source || !this.visibility.permits(stage, manual)) return;
    this.stop();
    const player = document.createElement("video");
    const listeners = new AbortController();
    const options = { signal: listeners.signal };
    player.playsInline = true;
    player.preload = "none";
    player.muted = true;
    player.loop = true;
    player.hidden = true;
    player.setAttribute("aria-hidden", "true");
    const requestedAt = performance.now();
    this.active = { stage, player, button, manual, listeners };
    const failed = () => {
      if (this.active?.player !== player) return;
      const missing = mediaWasConfirmedMissing(source, requestedAt);
      this.visibility.pause(stage);
      this.stop(stage);
      if (missing && unavailable) {
        unavailable();
        return;
      }
      button.title = "Inline video unavailable. Open artwork for details.";
    };
    player.addEventListener("error", failed, { ...options, once: true });
    player.addEventListener(
      "playing",
      () => {
        if (this.active?.player === player) player.hidden = false;
      },
      options,
    );
    player.src = source;
    preview.append(player);
    button.removeAttribute("title");
    button.textContent = "Ⅱ";
    button.setAttribute("aria-label", "Pause video on card");
    void player.play().catch(() => {
      if (!player.error) failed();
    });
  }

  stop(stage?: HTMLElement): boolean {
    if (!this.active || (stage && this.active.stage !== stage)) return false;
    const { player, button, listeners } = this.active;
    this.active = undefined;
    listeners.abort();
    player.pause();
    player.removeAttribute("src");
    player.load();
    player.remove();
    button.textContent = "▶";
    button.setAttribute("aria-label", "Play video on card");
    this.visibility.refresh();
    return true;
  }

  dispose(): void {
    this.visibility.dispose();
    this.stop();
    this.lifetime.disconnect();
    this.listeners.abort();
  }
}
