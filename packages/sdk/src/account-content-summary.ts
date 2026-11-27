import "./account-content-summary.css";

export type AccountContentStatus = {
  available: boolean;
  imported?: boolean;
  importState?: "never" | "unavailable" | "current" | "stale";
  running?: "import" | "tags" | null;
  failed?: boolean;
  generation?: string | null;
  retryIn?: number;
  counts?: { creators: number; tags: number; artwork: number } | null;
  switches?: { accounts: boolean; tags: boolean; artwork: boolean };
};

type SummaryView = {
  root: HTMLElement;
  status: HTMLElement;
  refresh: HTMLButtonElement;
};

function describe(data: AccountContentStatus): string {
  const counts = data.counts;
  let countsText = "";
  if (counts) {
    if (!counts.creators && !counts.tags && !counts.artwork) {
      countsText = " Nothing is hidden in the saved Civitai controls.";
    } else {
      const list = [
        [counts.creators, "hidden or blocked creator", data.switches?.accounts],
        [counts.tags, "hidden tag", data.switches?.tags],
        [counts.artwork, "hidden artwork", data.switches?.artwork],
      ] as const;
      countsText =
        " " +
        list
          .map(
            ([count, label, enabled]) =>
              `${count.toLocaleString()} ${label}${count === 1 ? "" : "s"}${enabled === false ? " (paused locally)" : ""}`,
          )
          .join(", ") +
        ".";
    }
  }
  const notice =
    data.running === "import"
      ? "Reading Civitai preferences."
      : data.running === "tags"
        ? "Checking artwork tags."
        : data.failed
          ? data.imported
            ? "Refresh failed. Using the saved controls."
            : "Civitai controls could not be imported."
          : data.imported
            ? data.importState === "stale"
              ? "Saved controls are still active but may be out of date."
              : "Saved controls are active according to your local filter settings."
            : data.importState === "unavailable"
              ? "No current controls are available for this account. Import them to check which previews are eligible."
              : "Your Civitai content controls will apply once your account preferences are read.";
  return (
    notice +
    countsText +
    (data.failed && data.retryIn
      ? " Refresh will be available again shortly."
      : "")
  );
}

/** The host supplies an authenticated broker. This controller does not access the network itself. */
export function accountContentSummary(
  read: (refresh: boolean) => Promise<AccountContentStatus>,
  applied: () => void,
) {
  const views = new Set<SummaryView>();
  let timer: number | undefined;
  let generation = 0;
  let observed: string | null | undefined;
  let writePending = false;

  function present(view: SummaryView, data?: AccountContentStatus): void {
    if (!data) {
      if (!view.root.hidden) {
        view.refresh.disabled = false;
        view.status.textContent = "Civitai content controls are unavailable.";
      }
      return;
    }
    view.root.hidden = !data.available;
    if (!data.available) return;
    view.refresh.disabled = Boolean(data.running || data.retryIn);
    view.refresh.textContent = data.imported
      ? "Refresh Civitai content controls"
      : "Import Civitai content controls";
    const text = describe(data);
    if (view.status.textContent !== text) view.status.textContent = text;
  }

  function publish(data?: AccountContentStatus): void {
    for (const view of views) {
      if (!view.root.isConnected) views.delete(view);
      else present(view, data);
    }
  }

  async function load(refresh = false): Promise<void> {
    if (writePending) return;
    const current = ++generation;
    window.clearTimeout(timer);
    if (refresh) {
      writePending = true;
      for (const view of views) view.refresh.disabled = true;
    }
    try {
      const data = await read(refresh);
      if (current !== generation) return;
      publish(data);
      if (
        observed !== undefined &&
        data.imported &&
        !data.running &&
        observed !== data.generation
      ) {
        observed = data.generation;
        applied();
      } else if (!data.running || observed === undefined) {
        observed = data.generation;
      }
      if (data.running || data.retryIn)
        timer = window.setTimeout(() => void load(), 1000);
    } catch {
      if (current === generation) publish();
    } finally {
      if (refresh) writePending = false;
    }
  }

  function bind(view: SummaryView): void {
    views.add(view);
    view.refresh.addEventListener("click", () => void load(true));
  }

  function addProfilePanel(parent: HTMLElement): void {
    const root = document.createElement("section");
    root.hidden = true;
    root.className = "profile-panel profile-content-summary";
    root.setAttribute("aria-label", "Civitai content controls");
    const heading = document.createElement("h5");
    heading.textContent = "Civitai content controls";
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    const management = document.createElement("a");
    management.href = "https://civitai.red/user/account";
    management.target = "_blank";
    management.rel = "noopener noreferrer";
    management.textContent = "Manage on Civitai ↗";
    const refresh = document.createElement("button");
    refresh.type = "button";
    refresh.textContent = "Import Civitai content controls";
    const actions = document.createElement("div");
    actions.className = "actions account-content-summary-actions";
    actions.append(refresh, management);
    root.append(heading, status, actions);
    parent.append(root);
    bind({ root, status, refresh });
    void load();
  }

  return { bind, load, addProfilePanel };
}
