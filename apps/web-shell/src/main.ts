import { buildNavigation, isPageId, pages, type PageId } from "./navigation";
import { createDataPanel } from "./data";

type Theme = "system" | "dark" | "light";
type Preferences = {
  theme: Theme;
  port: number;
  preview_ratings: string[];
  collection_hours: 12 | 24;
};
type Settings = { revision: number; values: Preferences; listenerMode: string };
type Diagnostics = {
  events: { code: string; at: string }[];
  safeMode: boolean;
  listenerMode: string;
};

function element<T extends HTMLElement = HTMLElement>(id: string): T {
  const found = document.getElementById(id);
  if (!found) throw new Error("Missing workspace element");
  return found as T;
}

async function request<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(path, {
    cache: "no-store",
    signal: AbortSignal.timeout(5_000),
    ...(body === undefined
      ? {}
      : {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
  });
  const payload: unknown = await response.json();
  if (!response.ok) {
    const reason =
      typeof payload === "object" && payload !== null && "detail" in payload
        ? payload.detail
        : null;
    throw new Error(
      typeof reason === "string" ? reason : "Request could not be completed.",
    );
  }
  return payload as T;
}

let settings: Settings | undefined;
let diagnostics: Diagnostics | undefined;
const form = element<HTMLFormElement>("settings-form");
const save = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
const reload = element<HTMLButtonElement>("reload-settings");
const settingsMessage = element("settings-message");
const theme = element<HTMLSelectElement>("theme");
const port = element<HTMLInputElement>("port");
const interval = element<HTMLSelectElement>("collection-interval");
const portError = element("port-error");
const safe = element<HTMLButtonElement>("safe-mode");
const report = element<HTMLButtonElement>("export");
const diagnosticsSummary = element("diagnostics-summary");
const levelInputs = [
  ...form.querySelectorAll<HTMLInputElement>('input[name="rating"]'),
];

let themeRevision = -1;
function applyTheme(snapshot: Settings): void {
  if (snapshot.revision < themeRevision) return;
  themeRevision = snapshot.revision;
  document.documentElement.dataset.theme = snapshot.values.theme;
}

function clearPortError(): void {
  port.removeAttribute("aria-invalid");
  portError.textContent = "";
}
port.addEventListener("input", clearPortError);

async function loadSettings(): Promise<void> {
  clearPortError();
  save.disabled = true;
  reload.disabled = true;
  try {
    settings = await request<Settings>("/api/settings");
    theme.value = settings.values.theme;
    port.value = String(settings.values.port);
    interval.value = String(settings.values.collection_hours);
    for (const input of levelInputs)
      input.checked = settings.values.preview_ratings.includes(input.value);
    applyTheme(settings);
    settingsMessage.textContent = "";
    save.disabled = false;
  } catch {
    settings = undefined;
    settingsMessage.textContent = "Settings could not be loaded.";
  } finally {
    reload.disabled = false;
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (settings) void saveSettings(settings);
});
reload.addEventListener("click", () => void loadSettings());

async function saveSettings(snapshot: Settings): Promise<void> {
  save.disabled = true;
  reload.disabled = true;
  clearPortError();
  settingsMessage.textContent = "";
  const selected = levelInputs
    .filter((input) => input.checked)
    .map((input) => input.value);
  try {
    settings = await request<Settings>("/api/settings", {
      revision: snapshot.revision,
      values: {
        theme: theme.value,
        port: port.valueAsNumber,
        preview_ratings: selected,
        collection_hours: Number(interval.value),
      },
    });
    applyTheme(settings);
    settingsMessage.textContent = "Settings saved.";
  } catch (error) {
    if (port.valueAsNumber === 8765) {
      port.setAttribute("aria-invalid", "true");
      portError.textContent = "Port 8765 is reserved for OAuth.";
      port.focus();
    } else {
      settingsMessage.textContent =
        error instanceof Error ? error.message : "Settings could not be saved.";
    }
  } finally {
    save.disabled = false;
    reload.disabled = false;
  }
}

async function loadDiagnostics(): Promise<void> {
  safe.disabled = true;
  report.disabled = true;
  try {
    diagnostics = await request<Diagnostics>("/api/diagnostics");
    diagnosticsSummary.textContent = `Safe Mode is ${diagnostics.safeMode ? "on" : "off"}. Network: ${diagnostics.listenerMode}. ${diagnostics.events.length} local events.`;
    safe.textContent = diagnostics.safeMode
      ? "Turn off Safe Mode"
      : "Turn on Safe Mode";
    safe.disabled = false;
    report.disabled = false;
  } catch {
    diagnostics = undefined;
    diagnosticsSummary.textContent = "Diagnostics could not be loaded.";
  }
}

safe.addEventListener("click", () => {
  if (diagnostics) void toggleSafeMode(!diagnostics.safeMode);
});

async function toggleSafeMode(enabled: boolean): Promise<void> {
  safe.disabled = true;
  try {
    await request("/api/recovery", enabled);
  } catch {
    diagnosticsSummary.textContent = "Safe Mode could not be changed.";
    safe.disabled = false;
    return;
  }
  await loadDiagnostics();
}

report.addEventListener("click", () => {
  if (!diagnostics) return;
  const link = document.createElement("a");
  const handle = URL.createObjectURL(
    new Blob([JSON.stringify(diagnostics, null, 2)], {
      type: "application/json",
    }),
  );
  link.href = handle;
  link.download = "discovery-diagnostics.json";
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(handle), 0);
});

const loading = element("loading");
const statusElement = element("service-status");
const signIn = element<HTMLButtonElement>("sign-in");
const signOut = element<HTMLButtonElement>("sign-out");
const signInMessage = element("sign-in-message");
const offlineCloud = element("offline-cloud");
const retrySeconds = [36, 66, 126, 306, 906];

type Bootstrap = {
  authenticated: boolean;
  identityConfigured: boolean;
  cloud: string;
  blocked: string;
};

function retryAvailability(previous: Bootstrap, attempt = 0): void {
  const delay = retrySeconds[attempt];
  if (
    delay === undefined ||
    (previous.cloud !== "unavailable" &&
      previous.blocked !== "civitai-unavailable")
  )
    return;
  window.setTimeout(async () => {
    try {
      const current = await request<Bootstrap>("/api/bootstrap");
      if (
        current.authenticated !== previous.authenticated ||
        current.blocked !== previous.blocked
      ) {
        location.reload();
        return;
      }
      offlineCloud.hidden = current.cloud !== "unavailable";
      retryAvailability(current, attempt + 1);
    } catch {
      retryAvailability(previous, attempt + 1);
    }
  }, delay * 1_000);
}

signIn.addEventListener("click", async () => {
  signIn.disabled = true;
  try {
    const result = await fetch("/api/auth/start", {
      method: "POST",
      signal: AbortSignal.timeout(12_000),
    });
    const payload: { location?: string; detail?: string } = await result.json();
    if (!result.ok || !payload.location) {
      throw new Error(payload.detail ?? "Civitai sign-in could not start.");
    }
    const destination = new URL(payload.location);
    if (
      destination.origin !== "https://auth.civitai.com" ||
      destination.pathname !== "/api/auth/oauth/authorize"
    ) {
      throw new Error("The sign-in address did not match Civitai.");
    }
    location.assign(destination.href);
  } catch (error) {
    signInMessage.textContent =
      error instanceof Error ? error.message : "Sign-in could not start.";
    signIn.disabled = false;
  }
});

signOut.addEventListener("click", async () => {
  signOut.disabled = true;
  try {
    const result = await fetch("/api/auth/logout", {
      method: "POST",
      signal: AbortSignal.timeout(12_000),
    });
    if (!result.ok) throw new Error("Sign-out failed.");
    sessionStorage.removeItem("discovery-page");
    location.replace("/");
  } catch {
    statusElement.textContent = "Sign-out could not be completed. Try again.";
    signOut.disabled = false;
  }
});

async function boot(): Promise<void> {
  try {
    const local = await request<{ status: string }>("/healthz");
    if (local.status !== "ok") throw new Error("Health check failed");
    statusElement.textContent = "Local server is running";
    statusElement.dataset.state = "ready";
  } catch {
    loading.hidden = true;
    statusElement.textContent =
      "Local server is unavailable. Reload to try again.";
    statusElement.dataset.state = "unavailable";
    return;
  }
  try {
    const bootstrap = await request<Bootstrap>("/api/bootstrap");
    if (bootstrap.authenticated === true) {
      mountWorkspace();
      signOut.hidden = !bootstrap.identityConfigured;
      offlineCloud.hidden = bootstrap.cloud !== "unavailable";
    } else {
      element("welcome").hidden = false;
      signIn.hidden = !bootstrap.identityConfigured;
      signOut.hidden = bootstrap.blocked !== "civitai-unavailable";
      const wasRejected =
        new URLSearchParams(location.search).get("signin") === "failed";
      if (wasRejected)
        signInMessage.textContent = "Sign-in did not complete. Try again.";
      else if (bootstrap.blocked === "civitai-unavailable")
        signInMessage.textContent =
          "Civitai is unavailable. Local features require a connection.";
      else if (bootstrap.blocked === "verification-required")
        signInMessage.textContent =
          "Your verification expired or was revoked. Sign in again.";
      else if (!bootstrap.identityConfigured)
        signInMessage.textContent =
          "The installer has not configured Civitai sign-in.";
    }
    retryAvailability(bootstrap);
  } catch {
    loading.textContent =
      "The local session could not be checked. Reload to try again.";
    return;
  }
  loading.hidden = true;
}

function mountWorkspace(): void {
  const openData = createDataPanel(request);
  const layout =
    new URLSearchParams(location.search).get("layout") === "stacked"
      ? "stack"
      : "tabs";
  const select = buildNavigation(
    element("navigation"),
    (id) => open(id, false),
    layout,
  );
  function open(active: PageId, focus: boolean): void {
    for (const page of pages) element(page.id).hidden = active !== page.id;
    select(active);
    sessionStorage.setItem("discovery-page", active);
    if (focus) {
      const heading = element(active).querySelector("h2");
      heading?.setAttribute("tabindex", "-1");
      heading?.focus();
    }
    if (active === "settings") void loadSettings();
    else if (active === "data") openData();
    else if (active === "diagnostics") void loadDiagnostics();
    else if (active === "apps") void loadApps();
  }

  for (const button of document.querySelectorAll<HTMLButtonElement>(
    "[data-open]",
  )) {
    button.addEventListener("click", () => {
      const next = button.dataset.open ?? "";
      if (isPageId(next)) open(next, true);
    });
  }
  const initial = sessionStorage.getItem("discovery-page") ?? "";
  open(isPageId(initial) ? initial : "overview", false);
  if (initial !== "settings") {
    void request<Settings>("/api/settings")
      .then(applyTheme)
      .catch(() => undefined);
  }
}

async function loadApps(): Promise<void> {
  const message = element("app-message");
  try {
    const data = await request<{ optional: unknown[]; safeMode: boolean }>(
      "/api/apps",
    );
    message.textContent =
      data.optional.length === 0
        ? "No optional apps are installed."
        : "Optional apps are installed.";
    if (data.safeMode) message.textContent += " Safe Mode is on.";
  } catch {
    message.textContent = "The list of installed apps could not be loaded.";
  }
}

void boot();
