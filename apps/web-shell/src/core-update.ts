import { confirmAction } from "../../../packages/sdk/src/action-confirmation";

type UpdateStatus = {
  version: string;
  channel: "stable" | "preview";
  enabled: boolean;
  checked: boolean;
  phase: "idle" | "checking" | "staging" | "ready" | "unavailable";
  ready: boolean;
  available: string | null;
  bytes: number;
  total: number;
  outcome: "installed" | "rolled-back" | null;
};
type Request = <T>(url: string, body?: unknown) => Promise<T>;

export function mountCoreUpdate(
  surface: HTMLDetailsElement,
  request: Request,
): (managed: boolean) => void {
  const status = surface.querySelector<HTMLElement>("[data-core-status]")!;
  const result = surface.querySelector<HTMLElement>("[data-core-result]")!;
  const check = surface.querySelector<HTMLButtonElement>("[data-core-check]")!;
  const download = surface.querySelector<HTMLButtonElement>(
    "[data-core-download]",
  )!;
  const apply = surface.querySelector<HTMLButtonElement>("[data-core-apply]")!;
  const reopen =
    surface.querySelector<HTMLButtonElement>("[data-core-reopen]")!;
  const url = "/api/core-update";
  let available = false;
  let generation = 0;
  let timer: number | undefined;
  let restarting = false;

  function buttons(state?: UpdateStatus): void {
    const busy =
      restarting || state?.phase === "checking" || state?.phase === "staging";
    check.hidden = !available;
    check.disabled = busy || !state?.enabled;
    download.hidden = !available || !state?.available || state.ready;
    download.disabled = busy || !state?.enabled;
    apply.hidden = !available || !state?.ready;
    apply.disabled = busy || !state?.enabled;
  }

  function paint(state: UpdateStatus): void {
    buttons(state);
    result.textContent =
      state.outcome === "rolled-back"
        ? "The update did not start. Discovery kept the previous installed version."
        : state.outcome === "installed"
          ? `Version ${state.version} is installed.`
          : "";
    if (!state.enabled) {
      status.textContent = "Application update checks are turned off.";
    } else if (state.phase === "checking") {
      status.textContent = "Checking the signed release list…";
    } else if (state.phase === "staging") {
      const fraction = state.total ? state.bytes / state.total : 0;
      status.textContent = `Downloading and verifying the package (${Math.min(100, Math.trunc(fraction * 100))}%).`;
    } else if (state.phase === "unavailable") {
      status.textContent =
        "The release or package could not be verified. The installed version has not changed.";
    } else if (state.ready) {
      status.textContent = `Version ${state.available} is verified and ready to install.`;
    } else if (state.available) {
      status.textContent = `Version ${state.available} is available for the ${state.channel} installation.`;
    } else if (state.checked) {
      status.textContent = `${state.version} is up to date.`;
    } else {
      status.textContent = "No verified update check yet.";
    }
  }

  async function refresh(token: number): Promise<void> {
    if (
      token !== generation ||
      !available ||
      !surface.open ||
      surface.closest("[hidden]") ||
      restarting
    )
      return;
    try {
      const state = await request<UpdateStatus>(url);
      if (token !== generation) return;
      paint(state);
      if (state.phase === "checking" || state.phase === "staging") {
        timer = window.setTimeout(() => void refresh(token), 500);
      }
    } catch {
      if (token === generation) {
        status.textContent = "Could not read the local update status.";
        buttons();
      }
    }
  }

  async function start(action: "check" | "download"): Promise<void> {
    const token = ++generation;
    window.clearTimeout(timer);
    check.disabled = download.disabled = apply.disabled = true;
    try {
      const outcome = await request<{ started: boolean }>(url, { action });
      if (!outcome.started) throw new Error("Action not confirmed");
      await refresh(token);
    } catch {
      if (token === generation) {
        await refresh(token);
        status.textContent = "Could not start that update action.";
      }
    }
  }

  surface.addEventListener("toggle", () => {
    window.clearTimeout(timer);
    void refresh(++generation);
  });
  check.addEventListener("click", () => void start("check"));
  download.addEventListener("click", () => void start("download"));
  apply.addEventListener("click", () =>
    confirmAction(surface, apply, {
      title: "Install the verified application update",
      description:
        "Discovery will restart. This does not save any unsaved Settings changes.",
      confirm: "Install and restart",
      pending: "Requesting a restart…",
      failure: "A restart was not confirmed. The update was not retried.",
      apply: async () => {
        const response = await request<{ restarting: boolean }>(url, {
          action: "apply",
          confirmation: "restart-and-apply",
        });
        if (!response.restarting) throw new Error("Restart not confirmed");
        ++generation;
        window.clearTimeout(timer);
        restarting = true;
        buttons();
        reopen.hidden = false;
        status.textContent =
          "Discovery is restarting. Reload the app after it has started.";
      },
    }),
  );
  reopen.addEventListener("click", () => window.location.reload());
  return (managed) => {
    available = managed;
    window.clearTimeout(timer);
    buttons();
    if (!available) {
      status.textContent =
        "Install and run a verified application package to check for and apply core updates here.";
    }
    void refresh(++generation);
  };
}
