import { localMedia } from "./artwork-media";
import "./artwork-facts.css";

export type ArtworkFacts = {
  width: number | null;
  height: number | null;
  createdAt: number | null;
  model: string | null;
  reactions: number | null;
  prompt: string | null;
  negativePrompt: string | null;
  resources: string[];
  generation: Record<string, string>;
  tags: string[] | null;
};

type Source = {
  artwork: number;
  creatorWorks?: number;
  full?: string;
  read: (signal: AbortSignal) => Promise<ArtworkFacts | { filtered: true }>;
  onFiltered?: () => void;
};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const element = document.createElement(tag);
  element.textContent = text;
  return element;
}

function createdTime(stamp: number | null): HTMLElement {
  if (stamp === null || !Number.isSafeInteger(stamp))
    return node("span", "Unknown");
  const date = new Date(stamp);
  if (!Number.isFinite(date.getTime())) return node("span", "Unknown");
  const seconds = Math.max(0, (Date.now() - stamp) / 1000);
  const label =
    seconds < 3_600
      ? `${Math.max(1, Math.floor(seconds / 60))} minutes ago`
      : seconds < 86_400
        ? `${Math.floor(seconds / 3_600)} hours ago`
        : date.toLocaleDateString();
  const time = node("time", label);
  time.dateTime = date.toISOString();
  time.title = date.toLocaleString();
  return time;
}

export function renderArtworkFacts(
  target: HTMLElement,
  source: Source,
): () => void {
  const lifetime = new AbortController();
  target.classList.add("sdk-artwork-facts");
  target.tabIndex = 0;
  target.setAttribute("aria-label", "Artwork information");
  const title = node("h3", "Artwork information");
  const status = node("p");
  status.setAttribute("role", "status");
  const facts = node("div");
  const links = node("div");
  links.className = "actions";
  function link(label: string, path: string) {
    const item = node("a", label);
    item.href = path;
    item.target = "_blank";
    item.rel = "noopener noreferrer";
    links.append(item);
  }
  links.hidden = true;
  target.replaceChildren(title, links, status, facts);
  function paint(details: ArtworkFacts) {
    const properties = node("dl");
    if (source.creatorWorks !== undefined)
      properties.append(
        node("dt", "Creator artworks"),
        node("dd", source.creatorWorks.toLocaleString()),
      );
    for (const [key, value] of [
      ["Model", details.model ?? "Unknown"],
      [
        "Size",
        details.width && details.height
          ? `${details.width} × ${details.height}`
          : "Unknown",
      ],
      [
        "Reactions",
        details.reactions === null
          ? "Unknown"
          : details.reactions.toLocaleString(),
      ],
    ]) {
      properties.append(node("dt", key), node("dd", value));
    }
    const tags = node("dd");
    if (details.tags?.length) {
      const list = node("ul");
      list.className = "sdk-artwork-tags";
      list.setAttribute("role", "list");
      for (const tag of details.tags) list.append(node("li", tag));
      tags.append(list);
    } else {
      tags.textContent = details.tags ? "No tags" : "Tags unavailable";
    }
    properties.append(node("dt", "Tags"), tags);
    const created = node("dd");
    created.append(createdTime(details.createdAt));
    properties.append(node("dt", "Created"), created);
    const prompt = node("p", details.prompt ?? "No prompt metadata available.");
    prompt.className = "sdk-artwork-prompt";
    facts.replaceChildren(properties, node("h4", "Generation prompt"), prompt);
    const promptText = details.prompt;
    if (promptText !== null) {
      const copy = node("button", "Copy prompt");
      copy.type = "button";
      const copyStatus = node("p");
      copyStatus.setAttribute("role", "status");
      copy.addEventListener(
        "click",
        async () => {
          try {
            await navigator.clipboard.writeText(promptText);
            if (!lifetime.signal.aborted)
              copyStatus.textContent = "Prompt copied.";
          } catch {
            if (!lifetime.signal.aborted)
              copyStatus.textContent = "Select the prompt text to copy it.";
          }
        },
        { signal: lifetime.signal },
      );
      facts.append(copy, copyStatus);
    }
    if (
      details.negativePrompt ||
      details.resources.length ||
      Object.keys(details.generation).length
    ) {
      const settings = node("details");
      settings.append(node("summary", "Generation settings and resources"));
      if (details.negativePrompt) {
        const negative = node("p", details.negativePrompt);
        negative.className = "sdk-artwork-prompt";
        settings.append(node("h4", "Negative prompt"), negative);
      }
      const parameters = node("dl");
      for (const [key, value] of Object.entries(details.generation))
        parameters.append(node("dt", key), node("dd", value));
      if (parameters.children.length) settings.append(parameters);
      if (details.resources.length) {
        const resources = node("ul");
        for (const resource of details.resources)
          resources.append(node("li", resource));
        settings.append(node("h4", "Resources"), resources);
      }
      facts.append(settings);
    }
  }
  function read() {
    target.scrollTop = 0;
    status.textContent = "Loading artwork information…";
    facts.replaceChildren();
    void source
      .read(lifetime.signal)
      .then((loaded) => {
        if (lifetime.signal.aborted || !target.isConnected) return;
        if ("filtered" in loaded) {
          links.hidden = true;
          status.textContent =
            "This artwork is outside your current content controls.";
          source.onFiltered?.();
          return;
        }
        status.textContent = "";
        if (Number.isSafeInteger(source.artwork) && source.artwork > 0)
          link(
            "Open on Civitai",
            `https://civitai.com/images/${source.artwork}`,
          );
        const full = localMedia(source.full);
        if (full) link("Open full media", full);
        links.hidden = !links.hasChildNodes();
        paint(loaded);
      })
      .catch(() => {
        if (lifetime.signal.aborted || !target.isConnected) return;
        status.textContent = "Artwork information could not be loaded.";
        const retry = node("button", "Retry artwork information");
        retry.type = "button";
        retry.addEventListener("click", read, {
          once: true,
          signal: lifetime.signal,
        });
        facts.replaceChildren(retry);
      });
  }
  read();
  return () => {
    lifetime.abort();
    target.replaceChildren();
  };
}
