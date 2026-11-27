import { confirmAction } from "./action-confirmation";

type ImportPlan = {
  indexVersion: number;
  membership: "reuse" | "rebuild";
  datedWindows: number;
  verifiedWindows: number;
};
type ImportReport = {
  visited: number;
  added: number;
  existing: number;
  skipped: number;
  quarantined: number;
  feeds: number;
  memberships: number;
  already_imported: boolean;
};
export type ImportState =
  | { available: false }
  | {
      available: true;
      phase:
        | "idle"
        | "preview"
        | "running"
        | "stopping"
        | "canceled"
        | "complete"
        | "error";
      busy: boolean;
      ticket?: string;
      plan?: ImportPlan;
      rows?: number;
      result?: ImportReport | null;
      message?: string | null;
    };
export type ImportCommand = {
  action: "preview" | "migrate" | "cancel";
  ticket?: string;
  confirmed?: boolean;
};

function node<K extends keyof HTMLElementTagNameMap>(tag: K, label = "") {
  const value = document.createElement(tag);
  value.textContent = label;
  return value;
}

export function legacyArchivePanel(transport: {
  read: () => Promise<ImportState>;
  command: (action: ImportCommand) => Promise<ImportState>;
  changed: () => void;
}) {
  const root = node("section");
  root.className = "storage-section";
  root.setAttribute("aria-label", "Import a v3 archive");
  root.hidden = true;
  const actions = node("div");
  actions.className = "actions";
  const preview = node("button", "Preview selected archive");
  const start = node("button", "Import archive metadata");
  const cancel = node("button", "Stop archive import");
  for (const control of [preview, start, cancel]) control.type = "button";
  start.hidden = cancel.hidden = true;
  actions.append(preview, start, cancel);
  const details = node("p");
  details.className = "hint";
  const status = node("p");
  status.setAttribute("role", "status");
  const result = node("ul");
  result.hidden = true;
  root.append(
    node("h3", "Import a v3 archive"),
    node(
      "p",
      "The source was selected when Discovery started. Importing adds saved metadata without changing that file, your account, or your app settings.",
    ),
    actions,
    details,
    status,
    result,
  );

  let state: ImportState = { available: false };
  let generation = 0;
  let timer: number | undefined;
  let pending = false;
  function paint(next: ImportState) {
    const importing =
      state.available &&
      (state.phase === "running" || state.phase === "stopping");
    state = next;
    root.hidden = !next.available;
    if (!next.available) return;
    preview.disabled = pending || next.busy;
    start.hidden = !next.ticket || next.busy || next.phase === "complete";
    start.disabled = pending;
    cancel.hidden = !next.ticket || !next.busy;
    cancel.disabled = pending || next.phase === "stopping";
    const plan = next.plan;
    details.textContent = plan
      ? `${plan.verifiedWindows.toLocaleString()} verified Chicago periods out of ${plan.datedWindows.toLocaleString()}. ${plan.membership === "reuse" ? "Existing membership will be reused." : "Recoverable membership will be rebuilt in the new archive."}`
      : "";
    const message =
      next.message ||
      (next.phase === "running"
        ? `Staging archive metadata. ${(next.rows ?? 0).toLocaleString()} rows checked.`
        : next.phase === "stopping"
          ? "Stopping before publication."
          : next.phase === "complete"
            ? next.result?.already_imported
              ? "This source snapshot is already imported."
              : "Archive import complete."
            : next.phase === "preview"
              ? "Preview ready. No records have been changed."
              : next.busy
                ? "An import is already in progress."
                : "");
    if (message !== status.textContent) status.textContent = message;
    const report = next.result;
    result.hidden = !report;
    result.replaceChildren();
    if (report) {
      const links = report.memberships === 1 ? "membership" : "memberships";
      result.append(
        node(
          "li",
          `${report.added.toLocaleString()} added, ${report.existing.toLocaleString()} already present.`,
        ),
        node(
          "li",
          `${report.skipped.toLocaleString()} skipped and ${report.quarantined.toLocaleString()} kept without a preview.`,
        ),
        node(
          "li",
          `${report.feeds.toLocaleString()} feed receipts checked, ${report.memberships.toLocaleString()} ${links} added.`,
        ),
      );
    }
    if (importing && next.phase === "complete") transport.changed();
  }

  function schedule() {
    window.clearTimeout(timer);
    if (state.available && state.busy && !root.closest("[hidden]"))
      timer = window.setTimeout(() => void refresh(), 700);
  }

  async function refresh() {
    if (pending) return;
    const current = ++generation;
    try {
      const output = await transport.read();
      if (current !== generation) return;
      paint(output);
      schedule();
    } catch {
      if (current === generation && state.available) {
        status.textContent =
          "Import status could not be read. Reopen Storage to retry.";
        schedule();
      }
    }
  }

  async function command(action: ImportCommand, rethrow = false) {
    const current = ++generation;
    pending = true;
    window.clearTimeout(timer);
    paint(state);
    try {
      const output = await transport.command(action);
      if (current !== generation) return;
      pending = false;
      paint(output);
      schedule();
    } catch (error) {
      if (current !== generation) return;
      pending = false;
      paint(state);
      status.textContent =
        error instanceof Error ? error.message : "This import action failed.";
      schedule();
      if (rethrow) throw error;
    }
  }

  preview.addEventListener("click", () => void command({ action: "preview" }));
  cancel.addEventListener("click", () => {
    if (state.available && state.ticket)
      void command({ action: "cancel", ticket: state.ticket });
  });
  start.addEventListener("click", () => {
    if (!state.available || !state.ticket) return;
    const ticket = state.ticket;
    confirmAction(root, start, {
      title: "Import saved v3 metadata?",
      description:
        "Read the preselected v3 archive and merge supported records into this installation. Matching v4 records will not be replaced, and the source stays untouched.",
      confirm: "Confirm archive import",
      pending: "Starting the archive import.",
      failure:
        "The import could not start. Prepare a new preview if the source changed.",
      apply: () =>
        command({ action: "migrate", ticket, confirmed: true }, true),
      fallback: () => (cancel.hidden ? preview : cancel),
    });
  });
  return { root, refresh };
}
