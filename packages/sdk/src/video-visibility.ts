// The viewport policy is independent of how any module organizes its cards.
const DWELL_MS = 300;
const MIN_SHARE = 0.5;

type Candidate = {
  token: symbol;
  start: () => void;
  since: number | null;
  userPaused: boolean;
};

export class VideoVisibility {
  private readonly entries = new Map<HTMLElement, Candidate>();
  private readonly motion = matchMedia("(prefers-reduced-motion: reduce)");
  private readonly lifetime = new AbortController();
  private readonly intersection = new IntersectionObserver(() => this.queue(), {
    threshold: [0, MIN_SHARE, 1],
  });
  private readonly geometry = new ResizeObserver(() => this.queue());
  private readonly state = new MutationObserver((records) => {
    if (
      records.some(
        ({ target, attributeName }) =>
          (attributeName === "open" && target instanceof HTMLDialogElement) ||
          this.section === target ||
          (target instanceof Element && target.contains(this.section)),
      )
    )
      this.queue();
  });
  private frame = 0;
  private timer = 0;
  private disposed = false;

  constructor(
    private readonly section: HTMLElement,
    private readonly playing: () =>
      { stage: HTMLElement; manual: boolean } | undefined,
    private readonly release: () => void,
    private readonly occluder?: HTMLElement,
  ) {
    const options = { signal: this.lifetime.signal };
    const refresh = () => this.queue();
    this.motion.addEventListener("change", refresh, options);
    window.addEventListener("scroll", refresh, {
      ...options,
      passive: true,
      capture: true,
    });
    window.addEventListener("resize", refresh, options);
    window.visualViewport?.addEventListener("resize", refresh, options);
    document.addEventListener("visibilitychange", refresh, options);
    this.geometry.observe(section, { box: "border-box" });
    if (occluder) this.geometry.observe(occluder, { box: "border-box" });
    this.state.observe(document.body, {
      attributes: true,
      attributeFilter: ["open", "hidden"],
      subtree: true,
    });
  }

  offer(stage: HTMLElement, start?: () => void): void {
    const hadStage = this.entries.delete(stage);
    if (!start) {
      if (hadStage) this.intersection.unobserve(stage);
      return;
    }
    this.entries.set(stage, {
      token: Symbol(),
      start,
      since: null,
      userPaused: false,
    });
    if (!hadStage) this.intersection.observe(stage);
    this.queue();
  }

  pause(stage: HTMLElement): void {
    const candidate = this.entries.get(stage);
    if (candidate) candidate.userPaused = true;
    this.queue();
  }

  permits(stage: HTMLElement, manual: boolean): boolean {
    if (this.blocked()) return false;
    return manual
      ? this.share(stage) > 0
      : !this.motion.matches && this.share(stage) >= MIN_SHARE;
  }

  refresh(): void {
    this.queue();
  }

  private blocked(): boolean {
    return (
      this.disposed ||
      document.hidden ||
      !this.section.isConnected ||
      this.section.closest("[hidden]") !== null ||
      document.querySelector("dialog[open]") !== null
    );
  }

  private share(stage: HTMLElement): number {
    const bounds = stage.getBoundingClientRect();
    const root = document.documentElement;
    const width = Math.max(
      0,
      Math.min(bounds.right, root.clientWidth) - Math.max(0, bounds.left),
    );
    const height = Math.max(
      0,
      Math.min(bounds.bottom, root.clientHeight) -
        Math.max(
          0,
          this.occluder?.getBoundingClientRect().bottom ?? 0,
          bounds.top,
        ),
    );
    return bounds.width && bounds.height
      ? (width * height) / (bounds.width * bounds.height)
      : 0;
  }

  private evaluate(): void {
    window.clearTimeout(this.timer);
    this.timer = 0;
    const blocked = this.blocked();
    const current = this.playing();
    if (current && !this.permits(current.stage, current.manual)) this.release();
    const now = performance.now();
    let workable: [HTMLElement, Candidate] | undefined;
    let delay = Number.POSITIVE_INFINITY;
    for (const [stage, option] of this.entries) {
      if (!stage.isConnected) {
        this.offer(stage);
        continue;
      }
      const share = this.share(stage);
      if (share < MIN_SHARE || blocked || this.motion.matches) {
        option.since = null;
        if (!blocked && share < MIN_SHARE) option.userPaused = false;
        continue;
      }
      if (option.userPaused) continue;
      option.since ??= now;
      const remaining = DWELL_MS - (now - option.since);
      if (!workable && remaining <= 0) workable = [stage, option];
      else if (remaining > 0) delay = Math.min(delay, remaining);
    }
    if (this.playing()) return;
    if (workable && this.entries.get(workable[0])?.token === workable[1].token)
      workable[1].start();
    else if (Number.isFinite(delay))
      this.timer = window.setTimeout(() => this.queue(), delay);
  }

  private queue(): void {
    if (this.disposed || this.frame) return;
    this.frame = requestAnimationFrame(() => {
      this.frame = 0;
      this.evaluate();
    });
  }

  dispose(): void {
    this.disposed = true;
    window.clearTimeout(this.timer);
    cancelAnimationFrame(this.frame);
    this.state.disconnect();
    this.geometry.disconnect();
    this.intersection.disconnect();
    this.lifetime.abort();
    this.entries.clear();
  }
}
