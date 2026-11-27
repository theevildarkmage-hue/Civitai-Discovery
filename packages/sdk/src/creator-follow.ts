import { retryAccountRead } from "./action-recovery";

export type FollowProjection = { creator: number; following: boolean | null };
export type CreatorFollowAction = (
  artwork: number,
  desired?: boolean,
) => Promise<{ following: boolean | null }>;

type Group = {
  confirmed: Map<number, boolean | null>;
  controls: Set<() => boolean>;
  pending: Set<number>;
};
const groups = new WeakMap<object, Group>();

export function creatorFollowControl(
  scope: object,
  name: string,
  invoke: (desired?: boolean) => Promise<{ following: boolean | null }>,
  announce: (message: string) => void,
  onState?: (following: boolean | null | undefined) => void,
  selectionVersion?: () => number,
) {
  let group = groups.get(scope);
  if (!group) {
    group = { confirmed: new Map(), controls: new Set(), pending: new Set() };
    groups.set(scope, group);
  }
  const session = group;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "artist-follow";
  button.hidden = true;
  let initial: FollowProjection | undefined;
  let pending = false;

  function value(): boolean | null | undefined {
    if (!initial) return;
    return session.confirmed.has(initial.creator)
      ? session.confirmed.get(initial.creator)
      : initial.following;
  }

  function paint(): boolean {
    const shown = value();
    button.hidden = shown === undefined;
    button.disabled =
      pending ||
      (initial !== undefined && session.pending.has(initial.creator));
    button.textContent =
      shown === null ? "Check follow" : shown ? "✓ Following" : "+ Follow";
    button.setAttribute(
      "aria-label",
      shown === null
        ? `Check follow status for ${name}`
        : shown
          ? `Unfollow ${name}`
          : `Follow ${name}`,
    );
    if (typeof shown === "boolean")
      button.setAttribute("aria-pressed", String(shown));
    else button.removeAttribute("aria-pressed");
    onState?.(shown);
    return button.isConnected;
  }

  function redraw(): void {
    for (const refresh of session.controls)
      if (!refresh()) session.controls.delete(refresh);
  }

  function publish(creator: number, next: boolean | null): void {
    session.confirmed.set(creator, next);
    redraw();
  }

  button.addEventListener("click", async () => {
    const target = initial?.creator;
    const current = value();
    if (
      pending ||
      target === undefined ||
      current === undefined ||
      session.pending.has(target)
    )
      return;
    const ownedFocus = document.activeElement === button;
    const selection = selectionVersion?.();
    const active = () =>
      button.isConnected &&
      initial?.creator === target &&
      selectionVersion?.() === selection;
    pending = true;
    session.pending.add(target);
    redraw();
    announce(
      current === null
        ? "Checking Civitai follow status."
        : "Saving follow status to Civitai.",
    );
    try {
      let result: { following: boolean | null } | undefined;
      try {
        result = await invoke(current === null ? undefined : !current);
      } catch (error) {
        if (!active()) return;
        result = await retryAccountRead(
          error,
          active,
          () => invoke(),
          (message) => {
            publish(target, null);
            announce(message);
          },
        );
      }
      if (!result) return;
      if (!button.isConnected || initial?.creator !== target) return;
      if (typeof result.following !== "boolean")
        throw new Error("Follow state is unavailable.");
      publish(target, result.following);
      announce(
        result.following ? `Following ${name}.` : `Not following ${name}.`,
      );
    } catch {
      if (!button.isConnected || initial?.creator !== target) return;
      publish(target, null);
      announce(
        "Could not confirm follow status. Check the current state before trying again.",
      );
    } finally {
      pending = false;
      session.pending.delete(target);
      redraw();
      if (
        ownedFocus &&
        button.isConnected &&
        document.activeElement === document.body
      )
        button.focus();
    }
  });

  return {
    button,
    bind(next: FollowProjection) {
      if (
        !Number.isSafeInteger(next.creator) ||
        next.creator <= 0 ||
        (next.following !== null && typeof next.following !== "boolean")
      )
        return;
      initial = next;
      session.controls.add(paint);
      paint();
    },
    settleUnconfirmed() {
      if (!initial || initial.following !== null || pending) return;
      if (session.confirmed.has(initial.creator)) return;
      initial = undefined;
      paint();
    },
  };
}
