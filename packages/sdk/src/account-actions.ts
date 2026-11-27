import { retryAccountRead } from "./action-recovery";

const reactions = ["Like", "Dislike", "Laugh", "Cry", "Heart"] as const;
type Reaction = (typeof reactions)[number];
export type AccountActionState = {
  following: boolean | null;
  reactions: Reaction[];
  changed: boolean;
  stats?: Readonly<Record<string, number>>;
};
export type AccountActionCommand =
  | { kind: "follow"; desired: boolean }
  | { kind: "reaction"; desired: boolean; reaction: Reaction };

function button(label: string, run: () => void): HTMLButtonElement {
  const result = document.createElement("button");
  result.type = "button";
  result.textContent = label;
  result.addEventListener("click", run);
  return result;
}

export function accountActions(
  parent: HTMLElement,
  invoke: (command?: AccountActionCommand) => Promise<AccountActionState>,
  loadImmediately = false,
  observed?: (
    state: readonly string[] | null,
    stats?: Readonly<Record<string, number>>,
  ) => void,
): void {
  const area = document.createElement("section");
  area.className = "gallery-account-actions";
  area.setAttribute("aria-label", "Civitai account actions");
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  const controls = document.createElement("div");
  controls.className = "actions";
  area.append(status, controls);
  parent.replaceChildren(area);

  function launch(label: string): void {
    controls.replaceChildren(button(label, () => void run()));
  }

  function draw(state: AccountActionState, focus?: string): void {
    const items: HTMLButtonElement[] = [];
    if (state.following !== null) {
      const label = state.following ? "Unfollow creator" : "Follow creator";
      const follow = button(
        label,
        () => void run({ kind: "follow", desired: !state.following }, "follow"),
      );
      follow.dataset.control = "follow";
      items.push(follow);
    }
    for (const reaction of reactions) {
      const active = state.reactions.includes(reaction);
      const toggle = button(
        reaction,
        () =>
          void run({ kind: "reaction", desired: !active, reaction }, reaction),
      );
      toggle.setAttribute("aria-pressed", String(active));
      toggle.dataset.control = reaction;
      items.push(toggle);
    }
    controls.replaceChildren(...items);
    if (focus) items.find((item) => item.dataset.control === focus)?.focus();
  }

  async function run(
    command?: AccountActionCommand,
    focus?: string,
  ): Promise<void> {
    const trigger = document.activeElement;
    if (command) observed?.(null);
    const ownsFocus = () =>
      document.activeElement === trigger ||
      document.activeElement === document.body ||
      area.contains(document.activeElement);
    for (const control of controls.querySelectorAll("button"))
      control.disabled = true;
    status.textContent = command
      ? "Saving to Civitai."
      : "Reading your Civitai account.";
    try {
      const state = await invoke(command);
      if (!area.isConnected) return;
      observed?.(state.reactions, state.stats);
      status.textContent = command
        ? state.changed
          ? "Saved to Civitai."
          : "Already set on Civitai."
        : "These controls update your Civitai account.";
      draw(state, ownsFocus() ? (focus ?? "follow") : undefined);
    } catch (error) {
      if (!area.isConnected) return;
      try {
        const state = await retryAccountRead(
          error,
          () => area.isConnected,
          () => invoke(),
          (message) => {
            observed?.(null);
            status.textContent = message;
          },
        );
        if (!state) return;
        observed?.(state.reactions, state.stats);
        status.textContent = "Account access restored. No change was retried.";
        draw(state, ownsFocus() ? (focus ?? "follow") : undefined);
        return;
      } catch (retryError) {
        if (!area.isConnected) return;
        error = retryError;
      }
      status.textContent =
        error instanceof Error
          ? error.message
          : "Account state could not be read.";
      launch("Reload account actions");
      if (ownsFocus()) controls.querySelector("button")?.focus();
    }
  }

  if (loadImmediately) void run();
  else launch("Load account actions");
}
