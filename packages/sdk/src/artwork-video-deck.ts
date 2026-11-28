import { localMedia } from "./artwork-media";
import { createVideoFeedback } from "./video-feedback";
import { type PlaybackStatus, VideoPlayback } from "./video-playback";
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
    button: HTMLButtonElement;
    manual: boolean;
    playback: VideoPlayback;
    feedback: ReturnType<typeof createVideoFeedback>;
    phase: PlaybackStatus["phase"];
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
    const current = this.active;
    if (current?.stage === visual.stage) {
      if (
        ["failed", "offline", "awaiting-gesture", "paused"].includes(
          current.phase,
        )
      ) {
        current.manual = true;
        if (current.phase === "awaiting-gesture" || current.phase === "paused")
          current.playback.start();
        else current.playback.retry();
        return;
      }
      this.visibility.pause(visual.stage);
      current.playback.pause();
    } else this.start(visual, true);
  }

  private start(visual: Visual, manual: boolean): void {
    const { stage, preview, button, unavailable } = visual;
    const source = localMedia(visual.source);
    if (!source || !this.visibility.permits(stage, manual)) return;
    this.stop();
    const feedback = createVideoFeedback(stage, "card", (status) => {
      if (this.active?.playback !== playback) return;
      this.active.manual = true;
      if (status.action === "Play video") playback.start();
      else playback.retry();
    });
    const playback: VideoPlayback = new VideoPlayback({
      source,
      inline: true,
      eligible: () =>
        this.active?.playback === playback &&
        this.visibility.permits(stage, this.active.manual),
      ineligible: () => {
        // Media events can observe transient occlusion before the next frame.
        // Release the slot so a visible card never remains stuck without video.
        if (this.active?.playback === playback) this.stop(stage);
      },
      mount: (player) => {
        player.hidden = true;
        player.setAttribute("aria-hidden", "true");
        preview.append(player);
      },
      render: (status) => {
        const active = this.active;
        if (active?.playback !== playback) return;
        active.phase = status.phase;
        if (status.player)
          status.player.hidden = !["playing", "buffering"].includes(
            status.phase,
          );
        const wanted = [
          "playing",
          "buffering",
          "loading",
          "recovering",
        ].includes(status.phase);
        button.textContent = wanted ? "Ⅱ" : "▶";
        button.setAttribute(
          "aria-label",
          wanted ? "Pause video on card" : "Play video on card",
        );
        button.toggleAttribute(
          "data-video-recovery-action",
          !wanted && !!status.action,
        );
        feedback.update(status);
      },
      unavailable: unavailable
        ? () => {
            this.visibility.pause(stage);
            this.stop(stage);
            unavailable();
          }
        : undefined,
    });
    this.active = {
      stage,
      button,
      manual,
      feedback,
      playback,
      phase: "loading",
    };
    playback.start();
  }

  stop(stage?: HTMLElement): boolean {
    if (!this.active || (stage && this.active.stage !== stage)) return false;
    const { playback, feedback, button } = this.active;
    this.active = undefined;
    playback.dispose();
    feedback.dispose();
    button.removeAttribute("data-video-recovery-action");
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
