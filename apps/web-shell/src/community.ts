type Media = "image" | "video";
type Card = {
  artwork: number;
  media: Media;
  creator?: string;
  recommender?: string;
  submittedAt?: string;
};
type Quota = { used: number; limit: number; resetsAt: string };
type State = {
  state: string;
  quota?: Quota;
  items?: Card[];
  more?: string | null;
  submissions?: boolean;
  reporting?: boolean;
  item?: Card;
  intent?: string;
  previewHidden?: boolean;
};
type Request = <T>(path: string, body?: unknown) => Promise<T>;

const messages: Record<string, string> = {
  unavailable: "Community is temporarily unavailable.",
  reconnect:
    "Community needs a fresh sign-in. Sign out from Discovery and sign in again.",
  denied: "This verified account cannot access this Community operation.",
  expired: "This review or page expired. Refresh and try again.",
  busy: "Community is busy. Wait a moment and try again.",
  "read-only": "Community submissions are paused.",
  "member-quota": "You’ve used all three recommendations for this UTC week.",
  "creator-quota":
    "This creator has already been featured three times this UTC week.",
  duplicate: "This artwork has already been recommended.",
  "own-artwork": "Recommend another creator’s work, not your own.",
  "artwork-unavailable":
    "This artwork is unavailable or excluded by your content controls.",
};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
}

function button(label: string, run: () => void) {
  const el = node("button", label);
  el.type = "button";
  el.addEventListener("click", run);
  return el;
}

function artworkId(value: string): number | null {
  const raw = value.trim();
  let id = raw;
  if (!/^[1-9][0-9]{0,15}$/.test(id)) {
    try {
      const url = new URL(raw);
      if (
        url.protocol !== "https:" ||
        !["civitai.com", "www.civitai.com", "civitai.red"].includes(url.host) ||
        url.username ||
        url.password
      )
        return null;
      id = /^\/images\/([1-9][0-9]{0,15})\/?$/.exec(url.pathname)?.[1] ?? "";
    } catch {
      return null;
    }
  }
  const parsed = Number(id);
  return Number.isSafeInteger(parsed) && parsed > 0 ? parsed : null;
}

export function renderCommunity(
  section: HTMLElement,
  app: string,
  media: boolean,
  request: Request,
) {
  const status = node("p");
  status.setAttribute("role", "status");
  const browse = node("div");
  const controls = node("div");
  const contribution = node("div");
  section.append(status, controls, browse, contribution);
  const endpoint = `/api/app-community?app_id=${encodeURIComponent(app)}`;
  let generation = 0;
  let localFilter = "all";

  async function execute(path: string, body?: unknown): Promise<State> {
    try {
      return await request<State>(path, body);
    } catch {
      return { state: "unavailable" };
    }
  }

  function show(target: HTMLElement, state: State) {
    target.textContent =
      messages[state.state] ?? "Community is temporarily unavailable.";
  }

  function mediaElement(card: Card, intent?: string) {
    const url = new URLSearchParams({
      app_id: app,
      community: "true",
      artwork: String(card.artwork),
    });
    if (intent) url.set("intent", intent);
    const source = `/api/app-media?${url}`;
    if (card.media === "video") {
      const video = node("video");
      video.controls = true;
      video.preload = "metadata";
      video.setAttribute("playsinline", "");
      video.setAttribute(
        "aria-label",
        `Video by ${card.creator ?? "Community creator"}`,
      );
      video.src = source;
      return video;
    }
    const img = node("img");
    img.alt = `Artwork by ${card.creator ?? "Community creator"}`;
    img.src = source;
    return img;
  }

  function dialogFor(title: string, trigger: HTMLButtonElement) {
    const dialog = node("dialog");
    dialog.className = "community-dialog";
    dialog.setAttribute("aria-label", title);
    const frame = node("div");
    frame.className = "community-detail";
    frame.append(
      node("h4", title),
      button("Close", () => dialog.close()),
    );
    dialog.append(frame);
    section.append(dialog);
    dialog.addEventListener(
      "close",
      () => {
        dialog.remove();
        if (trigger.isConnected) trigger.focus();
      },
      { once: true },
    );
    dialog.showModal();
    return { dialog, frame };
  }

  function detail(card: Card, report: boolean, trigger: HTMLButtonElement) {
    const { dialog, frame } = dialogFor(`Artwork by ${card.creator}`, trigger);
    if (media) frame.append(mediaElement(card));
    if (report) {
      const label = node("label", "Report reason");
      const picker = node("select");
      for (const [value, text] of [
        ["inappropriate", "Inappropriate content"],
        ["abuse", "Abuse"],
        ["ownership", "Ownership concern"],
        ["unavailable", "Artwork unavailable"],
      ] as const) {
        const choice = node("option", text);
        choice.value = value;
        picker.append(choice);
      }
      label.append(picker);
      const note = node("p");
      note.setAttribute("role", "status");
      const send = button("Send report", async () => {
        send.disabled = true;
        const result = await execute(endpoint, {
          action: "report",
          artwork: card.artwork,
          reason: picker.value,
        });
        if (!dialog.isConnected) return;
        if (result.state === "reported") note.textContent = "Report recorded.";
        else show(note, result);
      });
      const moderation = node("div");
      moderation.className = "community-controls";
      moderation.append(label, send, note);
      frame.append(moderation);
    }
  }

  function form() {
    const panel = node("section");
    panel.className = "profile-panel community-contribute";
    const input = node("input");
    input.maxLength = 240;
    const label = node("label", "Civitai artwork URL or ID");
    label.append(input);
    const feedback = node("p");
    feedback.setAttribute("role", "status");
    const verify = button("Review recommendation", async () => {
      const artwork = artworkId(input.value);
      if (artwork === null) {
        feedback.textContent =
          "Enter a Civitai artwork link or its numeric ID.";
        return;
      }
      verify.disabled = true;
      feedback.textContent = "Checking artwork and eligibility…";
      const result = await execute(endpoint, { action: "verify", artwork });
      if (!panel.isConnected) return;
      verify.disabled = false;
      if (!result.item || !result.intent || result.state !== "review") {
        show(feedback, result);
        return;
      }
      const review = result.item;
      const { dialog, frame } = dialogFor("Review recommendation", verify);
      feedback.textContent = "";
      frame.append(
        node(
          "p",
          result.previewHidden
            ? "This artwork can be recommended, but its preview is hidden by your viewing ratings."
            : `Recommend this ${review.media} by ${review.creator}?`,
        ),
      );
      if (media && !result.previewHidden)
        frame.append(mediaElement(review, result.intent));
      const note = node("p");
      note.setAttribute("role", "status");
      const confirm = button("Submit recommendation", async () => {
        confirm.disabled = true;
        const submitted = await execute(endpoint, {
          action: "recommend",
          intent: result.intent,
        });
        if (!dialog.isConnected) return;
        if (submitted.state === "submitted") {
          dialog.close();
          void load(null, "Recommendation submitted.");
        } else show(note, submitted);
      });
      frame.append(confirm, note);
    });
    panel.append(node("h5", "Recommend artwork"), label, verify, feedback);
    return panel;
  }

  async function load(cursor: string | null, notice = "") {
    const version = ++generation;
    status.textContent = "Loading Community…";
    controls.replaceChildren();
    browse.replaceChildren();
    contribution.replaceChildren();
    const state = await execute(
      cursor ? `${endpoint}&cursor=${encodeURIComponent(cursor)}` : endpoint,
    );
    if (!section.isConnected || version !== generation) return;
    if (state.state !== "ready" || !state.items || !state.quota) {
      show(status, state);
      controls.append(button("Try again", () => void load(null)));
      return;
    }
    const quota = state.quota;
    const reset = new Intl.DateTimeFormat(undefined, {
      month: "short",
      day: "numeric",
      timeZone: "UTC",
    }).format(new Date(quota.resetsAt));
    status.textContent = [
      notice,
      `${quota.used} of ${quota.limit} recommendations used this UTC week. Resets ${reset} UTC.`,
      !state.submissions ? "New recommendations are unavailable." : "",
    ]
      .filter(Boolean)
      .join(" ");
    const filter = node("select");
    const label = node("label", "Media on this page");
    for (const [value, text] of [
      ["all", "All media"],
      ["image", "Images"],
      ["video", "Videos"],
    ] as const) {
      const option = node("option", text);
      option.value = value;
      filter.append(option);
    }
    filter.value = localFilter;
    label.append(filter);
    controls.className = "community-controls";
    controls.append(
      label,
      button(
        cursor ? "Start over" : "Refresh recommendations",
        () => void load(null),
      ),
    );
    const cards = node("div");
    cards.className = "community-cards";
    browse.append(cards);
    function paint() {
      cards.replaceChildren();
      for (const card of state.items ?? []) {
        if (localFilter !== "all" && localFilter !== card.media) continue;
        const panel = node("article");
        panel.className = "profile-panel";
        const action = button(`Open artwork by ${card.creator}`, () =>
          detail(card, !!state.reporting, action),
        );
        panel.append(
          node("h5", card.creator),
          node(
            "p",
            `${card.media === "video" ? "Video" : "Image"} · Recommended by ${card.recommender}`,
          ),
          action,
        );
        cards.append(panel);
      }
      if (!cards.childElementCount)
        cards.append(
          node(
            "p",
            "No recommendations match your current filters on this page.",
          ),
        );
    }
    filter.addEventListener("change", () => {
      localFilter = filter.value;
      paint();
    });
    paint();
    const next = state.more;
    if (next)
      browse.append(button("Next recommendations", () => void load(next)));
    if (state.submissions) contribution.append(form());
  }

  void load(null);
}
