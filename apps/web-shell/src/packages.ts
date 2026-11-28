type RequestJson = <T>(path: string, body?: unknown) => Promise<T>;
type Installed = {
  id: string;
  name: string;
  version: string;
  reviewed: boolean;
  rollback: boolean;
  automatic: boolean;
  stagedVersion: string | null;
};
type Review = { app: string; name: string; version: string };
type PackageState = {
  installed: Installed[];
  retained: string[];
  securityState?: "unavailable" | "verified-local";
  catalog: { available: boolean; releases: Review[] };
};

function byId<T extends HTMLElement>(id: string): T {
  return document.getElementById(id)! as T;
}

function makeAction(title: string, go: () => void): HTMLButtonElement {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = title;
  button.addEventListener("click", go);
  return button;
}

function text(tag: "h4" | "p", value: string): HTMLElement {
  const node = document.createElement(tag);
  node.textContent = value;
  return node;
}

export function createPackagePanel(
  request: RequestJson,
  refreshApps: () => void,
): {
  show: (allowed: boolean) => void;
  hide: () => void;
} {
  const panel = byId<HTMLDetailsElement>("package-panel");
  const form = byId<HTMLFormElement>("package-form");
  const submit = byId<HTMLButtonElement>("package-install");
  const result = byId<HTMLElement>("package-result");
  const local = byId<HTMLInputElement>("package-file");
  const release = byId<HTMLInputElement>("package-url");
  const digest = byId<HTMLInputElement>("package-sha256");
  const independent = byId<HTMLInputElement>("package-override");
  const current = byId<HTMLElement>("package-installed");
  const offers = byId<HTMLElement>("package-catalog");
  const retained = byId<HTMLElement>("package-retained");
  let queued = false;
  let trustUnavailable = false;

  async function load(): Promise<void> {
    try {
      display(await request<PackageState>("/api/packages"));
    } catch {
      result.textContent = "Package management is unavailable.";
    }
  }

  async function perform(command: object, success: string): Promise<void> {
    if (queued) return;
    queued = true;
    submit.disabled = true;
    result.textContent = "Working…";
    try {
      display(await request<PackageState>("/api/packages", command));
      result.textContent = success;
      refreshApps();
    } catch (error) {
      result.textContent =
        error instanceof Error ? error.message : "Package operation failed.";
    } finally {
      submit.disabled = trustUnavailable;
      queued = false;
    }
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = local.files?.item(0);
    const url = release.value.trim();
    const hash = digest.value.trim().toLowerCase();
    if (!file === !url || !/^[0-9a-f]{64}$/.test(hash)) {
      result.textContent =
        "Choose exactly one package source and enter its 64-character SHA-256.";
      return;
    }
    if (file && file.size > 65536) {
      result.textContent = "The package is larger than 64 KiB.";
      return;
    }
    let encoded: string | undefined;
    try {
      if (file) {
        let contents = "";
        for (const byte of new Uint8Array(await file.arrayBuffer()))
          contents += String.fromCharCode(byte);
        encoded = btoa(contents);
      }
    } catch {
      result.textContent = "The local package could not be read.";
      return;
    }
    void perform(
      {
        op: "install",
        url: url || undefined,
        package: encoded,
        sha256: hash,
        independent_override: independent.checked,
      },
      "Package installed. Review its permissions before enabling it.",
    );
  });

  function display(state: PackageState): void {
    offers.replaceChildren();
    current.replaceChildren();
    retained.replaceChildren();
    trustUnavailable = state.securityState === "unavailable";
    submit.disabled = trustUnavailable || queued;
    offers.append(text("h4", "Reviewed releases"));
    if (trustUnavailable) {
      const status = text(
        "p",
        "Local package security records could not be verified. Installation and activation are paused. Existing apps can be uninstalled. Restore a verified local security record and restart Discovery.",
      );
      status.setAttribute("role", "status");
      offers.append(status);
    }
    if (!state.catalog.available) {
      offers.append(
        text(
          "p",
          trustUnavailable
            ? "No signed catalog is available."
            : "No signed catalog is available. Independent packages can still be installed.",
        ),
      );
    } else if (!state.catalog.releases.length) {
      offers.append(text("p", "No reviewed releases are available."));
    }
    for (const offer of trustUnavailable ? [] : state.catalog.releases) {
      const section = document.createElement("div");
      section.className = "package-row";
      section.append(text("p", `${offer.name} · ${offer.version}`));
      section.append(
        makeAction(
          `Install reviewed ${offer.name}`,
          () =>
            void perform(
              { op: "reviewed-install", app: offer.app },
              "Reviewed release installed. Review its permissions before enabling it.",
            ),
        ),
      );
      offers.append(section);
    }
    if (state.installed.length) current.append(text("h4", "Managed packages"));
    for (const app of state.installed) {
      const section = document.createElement("div");
      section.className = "package-row";
      section.append(
        text(
          "p",
          `${app.name} · ${app.version} · ${app.reviewed ? "Reviewed" : "Independent"}`,
        ),
      );
      if (app.reviewed || app.automatic) {
        section.append(
          makeAction(
            app.automatic
              ? `Turn off automatic staging for ${app.name}`
              : `Automatically stage reviewed updates for ${app.name}`,
            () =>
              void perform(
                { op: "auto-update", app: app.id, automatic: !app.automatic },
                app.automatic
                  ? "Automatic staging is off."
                  : "Automatic staging is on. New versions still need your approval.",
              ),
          ),
        );
      }
      if (app.stagedVersion) {
        section.append(
          makeAction(
            `Apply staged ${app.name} ${app.stagedVersion}`,
            () =>
              void perform(
                { op: "apply-staged", app: app.id },
                "Staged version applied. Review its permissions before enabling it.",
              ),
          ),
        );
      }
      if (app.rollback)
        section.append(
          makeAction(
            `Rollback ${app.name}`,
            () =>
              void perform(
                { op: "rollback", app: app.id },
                "Previous version restored. Re-enable it after review.",
              ),
          ),
        );
      section.append(
        makeAction(
          `Uninstall ${app.name}`,
          () =>
            void perform(
              { op: "uninstall", app: app.id },
              "App uninstalled. Its settings were kept.",
            ),
        ),
      );
      current.append(section);
    }
    if (state.retained.length) retained.append(text("h4", "Retained settings"));
    for (const id of state.retained) {
      const section = document.createElement("div");
      section.className = "package-row";
      const label = document.createElement("label");
      label.className = "field";
      label.textContent = `Type ${id} to confirm permanent deletion of its settings`;
      const confirm = document.createElement("input");
      confirm.type = "text";
      label.append(confirm);
      section.append(
        label,
        makeAction(
          `Delete settings for ${id}`,
          () =>
            void perform(
              { op: "purge", app: id, confirmation: confirm.value },
              "That app’s retained settings were deleted.",
            ),
        ),
      );
      retained.append(section);
    }
  }
  panel.addEventListener("toggle", () => {
    if (panel.open && !panel.hidden) void load();
  });
  return {
    show: (allowed) => {
      panel.hidden = !allowed;
      if (allowed && panel.open) void load();
    },
    hide: () => {
      panel.hidden = true;
    },
  };
}
