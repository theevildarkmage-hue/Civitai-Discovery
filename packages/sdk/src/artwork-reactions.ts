const options = [
  ["Like", "likeCount", "👍", "Likes"],
  ["Heart", "heartCount", "❤️", "Hearts"],
  ["Laugh", "laughCount", "😆", "Laughs"],
  ["Cry", "cryCount", "😢", "Cries"],
] as const;

export type ArtworkReaction = (typeof options)[number][0];
export type ArtworkReactionCommand =
  [] | [reaction: ArtworkReaction, desired: boolean];
export type ReactionProjection = {
  reactions: readonly string[] | null | undefined;
  stats?: Readonly<Record<string, number>>;
};

export function paintArtworkReactions(
  bar: HTMLElement,
  state: ReactionProjection,
  toggle?: (reaction: ArtworkReaction, desired: boolean) => void,
  locked = false,
  focus?: ArtworkReaction,
): void {
  const chips: HTMLElement[] = [];
  let focusTarget: HTMLElement | undefined;
  for (const [reaction, key, symbol, label] of options) {
    const count = state.stats?.[key];
    const active = state.reactions?.includes(reaction) === true;
    if (count === undefined && !active && !toggle) continue;
    const chip = document.createElement(toggle ? "button" : "span");
    chip.textContent = `${symbol}${count === undefined ? "" : ` ${count.toLocaleString()}`}`;
    chip.setAttribute(
      "aria-label",
      `${label}${count === undefined ? "" : `: ${count}`}${active ? ", reacted" : ""}`,
    );
    chip.classList.toggle("reaction-active", active);
    if (chip instanceof HTMLButtonElement && toggle) {
      chip.type = "button";
      chip.dataset.reaction = reaction;
      chip.disabled = locked || state.reactions == null;
      if (state.reactions == null)
        chip.title =
          "Read your Civitai account state before changing this reaction.";
      else chip.setAttribute("aria-pressed", String(active));
      chip.addEventListener("click", () => toggle(reaction, !active));
      if (reaction === focus) focusTarget = chip;
    }
    chips.push(chip);
  }
  if (state.stats?.reactionCount !== undefined) {
    const total = document.createElement("span");
    total.className = "artist-reaction-total";
    total.textContent = `Total ${state.stats.reactionCount.toLocaleString()}`;
    total.setAttribute(
      "aria-label",
      `${state.stats.reactionCount.toLocaleString()} total reactions for this artwork`,
    );
    chips.push(total);
  }
  bar.replaceChildren(...chips);
  focusTarget?.focus();
}
