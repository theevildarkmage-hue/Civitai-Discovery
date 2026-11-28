// Adapts the pinned Civitai Artist Discovery 3.0.2 video lifecycle.
// See docs/third-party/civitai-artist-discovery-MIT.txt for its MIT notice.
import { localMedia, mediaWasConfirmedMissing } from "./artwork-media";

const NOTICE_MS = 2_000;
const NO_PROGRESS_MS = 15_000;
const PROLONGED_MS = 45_000;
const TICK_MS = 1_000;
const BACKOFF_MS = [3_000, 10_000] as const;
const RECOVERY_SPACING_MS = 1_000;
const MAX_SOURCES = 200;
const budgets = new Map<string, number>();
let nextRecovery = 0;

type Snapshot = { at: number; rate: number; volume: number; muted: boolean };
type Phase =
  | "loading"
  | "playing"
  | "buffering"
  | "paused"
  | "recovering"
  | "awaiting-gesture"
  | "failed"
  | "offline";

type Attempt = {
  player: HTMLVideoElement;
  listeners: AbortController;
  begin: number;
  usefulAt: number;
  episodeAt: number;
  time: number;
  buffer: number;
  ready: number;
  progressed: boolean;
  restoring: boolean;
  seeked: boolean;
  asked: boolean;
};

export type PlaybackStatus = {
  phase: Phase;
  player?: HTMLVideoElement;
  message: string;
  action?: "Play video" | "Retry video";
};

type Options = {
  source: string;
  inline: boolean;
  muted?: boolean;
  eligible: () => boolean;
  mount: (player: HTMLVideoElement) => void;
  render: (status: PlaybackStatus) => void;
  unavailable?: () => void;
  ineligible?: () => void;
};

export class VideoPlayback {
  private source: string | undefined;
  private attempt?: Attempt;
  private saved?: Snapshot;
  private timer = 0;
  private reloads = 0;
  private revision = 0;
  private disposed = false;
  private wanted = false;
  private reconnect = false;
  private restart = false;
  private lastStatus?: PlaybackStatus;
  private readonly life = new AbortController();

  constructor(private readonly options: Options) {
    this.source = localMedia(options.source);
    window.addEventListener(
      "online",
      () => {
        if (this.reconnect && this.alive()) this.recover();
      },
      { signal: this.life.signal },
    );
  }

  start(): void {
    if (!this.source || this.disposed || !this.options.eligible()) return;
    this.reconnect = false;
    this.wanted = true;
    this.begin();
  }

  pause(): void {
    if (this.disposed) return;
    this.remember();
    this.wanted = false;
    this.retire();
    this.publish("paused");
  }

  retry(): void {
    if (!this.source || this.disposed || !this.options.eligible()) return;
    this.remember();
    if (this.restart) this.saved = undefined;
    this.restart = false;
    this.reloads = 0;
    budgets.delete(this.source);
    this.start();
  }

  private alive(attempt?: Attempt): boolean {
    return (
      !this.disposed &&
      this.wanted &&
      this.options.eligible() &&
      (attempt === undefined || this.attempt === attempt)
    );
  }

  private publish(
    phase: Phase,
    message = "",
    action?: PlaybackStatus["action"],
  ): void {
    const player = this.attempt?.player;
    const previous = this.lastStatus;
    if (
      previous?.phase === phase &&
      previous.message === message &&
      previous.action === action &&
      previous.player === player
    )
      return;
    const next = { phase, player, message, action };
    this.lastStatus = next;
    this.options.render(next);
  }

  private remember(): void {
    const attempt = this.attempt;
    if (!attempt) return;
    const { player } = attempt;
    const time = attempt.restoring ? (this.saved?.at ?? 0) : player.currentTime;
    this.saved = {
      at: Number.isFinite(time) ? Math.max(time, 0) : 0,
      volume: player.volume,
      rate: player.playbackRate,
      muted: player.muted,
    };
  }

  private retire(): void {
    this.revision++;
    window.clearTimeout(this.timer);
    const old = this.attempt;
    this.attempt = undefined;
    if (!old) return;
    old.listeners.abort();
    old.player.pause();
    old.player.removeAttribute("src");
    old.player.removeAttribute("poster");
    old.player.preload = "none";
    old.player.load();
    old.player.remove();
  }

  private retireIneligible(): void {
    this.retire();
    this.options.ineligible?.();
  }

  private later(callback: () => void, delay: number): void {
    window.clearTimeout(this.timer);
    const revision = this.revision;
    this.timer = window.setTimeout(() => {
      if (revision !== this.revision) return;
      if (this.alive()) callback();
      else if (!this.options.eligible()) this.retireIneligible();
      else this.retire();
    }, delay);
  }

  private remaining(): boolean {
    return (
      this.source !== undefined &&
      this.reloads < (this.options.inline ? 1 : 2) &&
      (budgets.get(this.source) ?? 0) < 2
    );
  }

  private fail(text: string): void {
    this.remember();
    this.retire();
    this.wanted = false;
    this.publish("failed", text, "Retry video");
  }

  private recover(): void {
    const source = this.source;
    if (!source || !this.alive()) return;
    if (!this.remaining()) {
      this.fail("Video could not be loaded. Retry when ready.");
      return;
    }
    this.remember();
    this.retire();
    const offline = () => {
      this.reconnect = true;
      this.publish("offline", "Connection interrupted.", "Retry video");
    };
    if (!navigator.onLine) {
      offline();
      return;
    }
    this.reconnect = false;
    this.publish("recovering", "Retrying video…");
    const backoff = (budgets.get(source) ?? 0) ? BACKOFF_MS[1] : BACKOFF_MS[0];
    const now = performance.now();
    const slot = Math.max(now + backoff, nextRecovery);
    nextRecovery = slot + RECOVERY_SPACING_MS;
    this.later(() => {
      if (!navigator.onLine) {
        offline();
        return;
      }
      if (!this.remaining()) {
        this.fail("Video could not be loaded. Retry when ready.");
        return;
      }
      this.reloads++;
      const old = budgets.get(source) ?? 0;
      budgets.delete(source);
      budgets.set(source, old + 1);
      while (budgets.size > MAX_SOURCES) {
        const first = budgets.keys().next().value;
        if (first === undefined) break;
        budgets.delete(first);
      }
      this.begin();
    }, slot - now);
  }

  private countProgress(attempt: Attempt): void {
    if (!this.alive(attempt)) return;
    const { player } = attempt;
    const time = player.currentTime;
    if (
      !player.seeking &&
      !attempt.restoring &&
      Math.abs(time - attempt.time) > 0.05
    ) {
      attempt.time = time;
      attempt.usefulAt = attempt.episodeAt = performance.now();
      attempt.progressed = true;
      this.publish("playing");
    }
  }

  private watchdog(attempt: Attempt): void {
    if (!this.alive(attempt)) return;
    this.countProgress(attempt);
    const { player } = attempt;
    const now = performance.now();
    let buffer = 0;
    for (let i = 0; i < player.buffered.length; i++)
      buffer = Math.max(buffer, player.buffered.end(i));
    if (buffer > attempt.buffer + 0.05 || player.readyState > attempt.ready)
      attempt.usefulAt = now;
    attempt.buffer = Math.max(buffer, attempt.buffer);
    attempt.ready = Math.max(player.readyState, attempt.ready);

    if (now - attempt.usefulAt >= NO_PROGRESS_MS) {
      if (attempt.restoring) {
        this.restart = true;
        this.fail(
          "Could not resume this video. Retry to play from the beginning.",
        );
      } else this.recover();
      return;
    }
    if (now - attempt.episodeAt >= NOTICE_MS) {
      const long = now - attempt.episodeAt >= PROLONGED_MS;
      this.publish(
        attempt.progressed ? "buffering" : "loading",
        long
          ? "Still buffering…"
          : attempt.progressed
            ? "Buffering…"
            : "Loading video…",
        long ? "Retry video" : undefined,
      );
    }
    this.later(() => this.watchdog(attempt), TICK_MS);
  }

  private request(attempt: Attempt): void {
    if (!this.alive(attempt) || attempt.asked) return;
    const { player } = attempt;
    if (attempt.restoring) {
      if (!player.readyState) return;
      const saved = this.saved?.at ?? 0;
      const at = Number.isFinite(player.duration)
        ? Math.min(saved, Math.max(0, player.duration - 0.1))
        : saved;
      let available = false;
      for (let i = 0; i < player.seekable.length; i++)
        available ||=
          at >= player.seekable.start(i) && at <= player.seekable.end(i);
      if (!available) return;
      if (!attempt.seeked) {
        attempt.seeked = true;
        player.currentTime = at;
      }
      if (player.seeking || Math.abs(player.currentTime - at) > 0.5) return;
      attempt.restoring = false;
      attempt.time = player.currentTime;
    }
    attempt.asked = true;
    const revision = this.revision;
    void player.play().catch((error: DOMException) => {
      if (
        !this.alive(attempt) ||
        revision !== this.revision ||
        error.name === "AbortError"
      )
        return;
      if (error.name === "NotAllowedError" && !player.muted) {
        player.muted = true;
        attempt.asked = false;
        this.request(attempt);
      } else if (error.name === "NotAllowedError") {
        this.retire();
        this.wanted = false;
        this.publish(
          "awaiting-gesture",
          "Press Play to start the video.",
          "Play video",
        );
      } else if (player.error) this.mediaError(attempt);
      else if (error.name === "NotSupportedError")
        this.fail(
          "Video unavailable or unsupported. Try opening it on Civitai.",
        );
      else this.recover();
    });
  }

  private mediaError(attempt: Attempt): void {
    if (!this.alive(attempt) || !this.source) return;
    if (
      mediaWasConfirmedMissing(this.source, attempt.begin) &&
      this.options.unavailable
    ) {
      this.retire();
      this.wanted = false;
      this.options.unavailable();
      return;
    }
    const code = attempt.player.error?.code;
    if (code === MediaError.MEDIA_ERR_ABORTED) {
      this.retire();
      this.wanted = false;
      this.publish("paused");
    } else if (
      code === MediaError.MEDIA_ERR_DECODE ||
      code === MediaError.MEDIA_ERR_SRC_NOT_SUPPORTED
    )
      this.fail("Video unavailable or unsupported. Try opening it on Civitai.");
    else this.recover();
  }

  private begin(): void {
    if (!this.source || !this.alive()) return;
    this.retire();
    const player = document.createElement("video");
    const now = performance.now();
    const attempt: Attempt = {
      player,
      listeners: new AbortController(),
      begin: now,
      usefulAt: now,
      episodeAt: now,
      time: 0,
      buffer: 0,
      ready: 0,
      progressed: false,
      restoring: !!this.saved?.at,
      seeked: false,
      asked: false,
    };
    this.attempt = attempt;
    player.playsInline = player.loop = true;
    player.preload = "auto";
    player.muted =
      this.options.inline || (this.saved?.muted ?? this.options.muted ?? true);
    player.volume = this.saved?.volume ?? 1;
    // Native load() restores the default rate when a new src is installed.
    // Set both so a replaced player does not silently revert to normal speed.
    player.defaultPlaybackRate = this.saved?.rate ?? 1;
    player.playbackRate = player.defaultPlaybackRate;
    const listener = (name: string, run: () => void) => {
      player.addEventListener(
        name,
        () => {
          if (this.disposed || this.attempt !== attempt) return;
          if (!this.options.eligible()) this.retireIneligible();
          else run();
        },
        { signal: attempt.listeners.signal },
      );
    };
    for (const event of ["loadedmetadata", "loadeddata", "canplay", "seeked"])
      listener(event, () => this.request(attempt));
    listener("progress", () => {
      if (
        !attempt.progressed &&
        player.networkState === HTMLMediaElement.NETWORK_LOADING
      )
        attempt.usefulAt = performance.now();
      this.request(attempt);
    });
    listener("playing", () => this.publish("playing"));
    // Native progress also avoids aliasing a short loop with the one-second poll.
    listener("timeupdate", () => this.countProgress(attempt));
    listener("play", () => {
      if (this.wanted) return;
      this.wanted = true;
      attempt.usefulAt = attempt.episodeAt = performance.now();
      this.later(() => this.watchdog(attempt), TICK_MS);
    });
    listener("pause", () => {
      if (!this.wanted || player.ended) return;
      this.wanted = false;
      this.revision++;
      window.clearTimeout(this.timer);
      this.remember();
      this.publish("paused");
    });
    listener("error", () => this.mediaError(attempt));
    this.options.mount(player);
    player.src = this.source;
    this.publish("loading");
    this.request(attempt);
    this.later(() => this.watchdog(attempt), TICK_MS);
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.wanted = false;
    this.life.abort();
    this.retire();
  }
}
