import { buildNavigation, isPageId, pages, type PageId } from "./navigation";
import { createDataPanel } from "./data";
import { createAppPanel } from "./apps";
import { RequestError } from "./request-error";
import {
  configureDetailVideoSound,
  loadArtworkAppearance,
} from "../../../packages/sdk/src/artwork-appearance";

type Theme = "system" | "dark" | "light";
type Preferences = {
  theme: Theme;
  port: number;
  preview_ratings: string[];
  collection_hours: 12 | 24;
  collection_coverage: "safe" | "mature" | "all";
  detail_video_sound: boolean;
  apply_account_filters: boolean;
  apply_artwork_filters: boolean;
  apply_tag_filters: boolean;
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

async function request<T>(
  path: string,
  body?: unknown,
  options?: { keepalive?: boolean; signal?: AbortSignal },
): Promise<T> {
  const timeout = AbortSignal.timeout(
    path.startsWith("/api/app-gallery-actions?") ||
      path.startsWith("/api/app-artwork-collections?") ||
      path.startsWith("/api/app-hide-artist?") ||
      path.startsWith("/api/app-profile?")
      ? 20_000
      : path.startsWith("/api/app-artwork-facts?") ||
          path.startsWith("/api/app-gallery-decorations?")
        ? 12_000
        : 5_000,
  );
  const response = await fetch(path, {
    cache: "no-store",
    keepalive: options?.keepalive,
    signal: options?.signal
      ? AbortSignal.any([timeout, options.signal])
      : timeout,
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
    if (typeof reason === "object" && reason !== null && "message" in reason) {
      const { message } = reason;
      const code = "code" in reason ? reason.code : null;
      if (typeof message === "string")
        throw new RequestError(
          message,
          typeof code === "string" ? code : undefined,
        );
    }
    throw new RequestError(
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
const collectionCoverage = element<HTMLSelectElement>("collection-coverage");
const playbackSound = element<HTMLInputElement>("detail-video-sound");
const portError = element("port-error");
const safe = element<HTMLButtonElement>("safe-mode");
const report = element<HTMLButtonElement>("export");
const diagnosticsSummary = element("diagnostics-summary");
const contentPanel = element("account-content-controls");
const contentStatus = element("content-control-status");
const importContent = element<HTMLButtonElement>("import-content-controls");
const accountFilter = element<HTMLInputElement>("apply-account-filters");
const artworkFilter = element<HTMLInputElement>("apply-artwork-filters");
const tagFilter = element<HTMLInputElement>("apply-tag-filters");
type ContentStatus = {
  available: boolean;
  imported?: boolean;
  running?: "import" | "tags" | null;
  failed?: boolean;
  generation?: string | null;
};
let controlPoll: number | undefined;
let controlGeneration: string | null | undefined;
loadArtworkAppearance();
function announceContentChange(): void {
  window.dispatchEvent(new Event("discovery-content-change"));
  try {
    localStorage.setItem("discovery-content-change", String(Date.now()));
  } catch {
    // The settings commit and this tab still work without browser storage.
  }
}
window.addEventListener("storage", (event) => {
  if (event.key === "discovery-content-change") {
    window.dispatchEvent(new Event("discovery-content-change"));
  }
  if (event.key === "discovery-preferences-revision") {
    void request<Settings>("/api/settings")
      .then(applyPreferences)
      .catch(() => undefined);
  }
});
function showContent(data: ContentStatus): void {
  contentPanel.hidden = !data.available;
  if (!data.available) return;
  if (
    controlGeneration !== undefined &&
    controlGeneration !== data.generation &&
    data.imported &&
    !data.running
  )
    announceContentChange();
  controlGeneration = data.generation;
  importContent.disabled = Boolean(data.running);
  importContent.textContent = data.imported
    ? "Refresh Civitai content controls"
    : "Import Civitai content controls";
  contentStatus.textContent =
    data.running === "import"
      ? "Reading Civitai preferences."
      : data.running === "tags"
        ? "Checking artwork tags."
        : data.failed
          ? data.imported
            ? "Refresh failed. Using the saved controls."
            : "Civitai controls could not be imported."
          : data.imported
            ? "Saved controls are active according to the switches above. Check artwork tags in Daily Gallery when needed."
            : "Read your account controls into this installation without changing anything on Civitai.";
  window.clearTimeout(controlPoll);
  if (data.running) {
    controlPoll = window.setTimeout(() => void loadContent(), 1000);
  }
}
async function loadContent(): Promise<void> {
  try {
    showContent(await request<ContentStatus>("/api/content-controls"));
  } catch {
    if (!contentPanel.hidden)
      contentStatus.textContent = "Content controls are unavailable.";
  }
}
importContent.addEventListener("click", async () => {
  importContent.disabled = true;
  try {
    showContent(await request<ContentStatus>("/api/content-controls", {}));
  } catch {
    importContent.disabled = false;
    contentStatus.textContent = "Civitai controls could not be imported.";
  }
});
const levelInputs = [
  ...form.querySelectorAll<HTMLInputElement>('input[name="rating"]'),
];

let preferenceRevision = -1;
function applyPreferences(snapshot: Settings): void {
  if (snapshot.revision < preferenceRevision) return;
  preferenceRevision = snapshot.revision;
  document.documentElement.dataset.theme = snapshot.values.theme;
  configureDetailVideoSound(snapshot.values.detail_video_sound === true);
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
    collectionCoverage.value = settings.values.collection_coverage;
    playbackSound.checked = settings.values.detail_video_sound;
    for (const input of levelInputs)
      input.checked = settings.values.preview_ratings.includes(input.value);
    accountFilter.checked = settings.values.apply_account_filters;
    artworkFilter.checked = settings.values.apply_artwork_filters;
    tagFilter.checked = settings.values.apply_tag_filters;
    void loadContent();
    applyPreferences(settings);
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
        collection_coverage: collectionCoverage.value,
        detail_video_sound: playbackSound.checked,
        apply_account_filters: accountFilter.checked,
        apply_artwork_filters: artworkFilter.checked,
        apply_tag_filters: tagFilter.checked,
      },
    });
    applyPreferences(settings);
    settingsMessage.textContent = "Settings saved.";
    const { values } = settings;
    if (
      values.preview_ratings.join() !==
        snapshot.values.preview_ratings.join() ||
      values.apply_account_filters !== snapshot.values.apply_account_filters ||
      values.apply_artwork_filters !== snapshot.values.apply_artwork_filters ||
      values.apply_tag_filters !== snapshot.values.apply_tag_filters
    )
      announceContentChange();
    try {
      localStorage.setItem(
        "discovery-preferences-revision",
        String(settings.revision),
      );
    } catch {
      // The settings commit and this tab still work without browser storage.
    }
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
  window.dispatchEvent(new Event("discovery-registry-change"));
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
const cancelSignIn = element<HTMLButtonElement>("cancel-sign-in");
const account = element("account");
const accountToggle = element<HTMLButtonElement>("account-toggle");
const accountDropdown = element("account-dropdown");
const accountAvatar = element<HTMLImageElement>("account-avatar");
const signInMessage = element("sign-in-message");
const offlineCloud = element("offline-cloud");
const retrySeconds = [36, 66, 126, 306, 906];

type Bootstrap = {
  authenticated: boolean;
  identityConfigured: boolean;
  cloud: string;
  blocked: string;
  account?: { name: string | null; avatar: boolean } | null;
};

function setAccountOpen(open: boolean, restore = false): void {
  accountToggle.setAttribute("aria-expanded", String(open));
  accountDropdown.hidden = !open;
  if (restore) accountToggle.focus();
}

accountToggle.addEventListener("click", () =>
  setAccountOpen(accountDropdown.hidden === true),
);
account.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && !accountDropdown.hidden)
    setAccountOpen(false, true);
});
document.addEventListener("click", (event) => {
  if (event.target instanceof Node && !account.contains(event.target))
    setAccountOpen(false);
});
accountAvatar.addEventListener("load", () => {
  accountAvatar.hidden = false;
});
accountAvatar.addEventListener("error", () => {
  accountAvatar.hidden = true;
});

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
      updateWorkspaceConnection(current);
      retryAvailability(current, attempt + 1);
    } catch {
      retryAvailability(previous, attempt + 1);
    }
  }, delay * 1_000);
}

function updateWorkspaceConnection(state: Bootstrap): void {
  const connection = element("workspace-connection");
  connection.hidden = !state.authenticated;
  connection.textContent =
    state.cloud === "online"
      ? "Discovery verified"
      : state.cloud === "unavailable"
        ? "Local mode"
        : "Local workspace";
}

async function startSignIn() {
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
}

signIn.addEventListener("click", () => void startSignIn());

async function logout(source: HTMLButtonElement): Promise<void> {
  source.disabled = true;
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
    source.disabled = false;
  }
}
signOut.addEventListener("click", () => void logout(signOut));
cancelSignIn.addEventListener("click", () => void logout(cancelSignIn));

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
      account.hidden = false;
      element("account-name").textContent =
        bootstrap.account?.name ?? "Local account";
      element("account-initial").textContent =
        Array.from(bootstrap.account?.name?.trim() ?? "")[0]?.toUpperCase() ??
        "?";
      if (bootstrap.account?.avatar) accountAvatar.src = "/api/account/avatar";
      mountWorkspace();
      updateWorkspaceConnection(bootstrap);
      signOut.hidden = !bootstrap.identityConfigured;
      offlineCloud.hidden = bootstrap.cloud !== "unavailable";
    } else {
      element("welcome").hidden = false;
      signIn.hidden = !bootstrap.identityConfigured;
      cancelSignIn.hidden = ![
        "civitai-unavailable",
        "enrollment-pending",
        "enrollment-ready",
        "enrollment-disabled",
      ].includes(bootstrap.blocked);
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
      else if (bootstrap.blocked === "enrollment-pending") {
        signIn.hidden = true;
        showEnrollmentStep();
        signInMessage.textContent =
          "Signed in with Civitai. Discovery enrollment is temporarily unavailable. We’ll retry automatically. Your workspace will open after enrollment is verified.";
      } else if (bootstrap.blocked === "enrollment-ready") {
        showEnrollmentStep();
        signIn.textContent = "Continue enrollment";
        signInMessage.textContent =
          "Civitai sign-in succeeded. Discovery is available again and needs fresh Civitai confirmation to finish enrollment.";
        void startSignIn();
      } else if (bootstrap.blocked === "enrollment-disabled") {
        signIn.hidden = true;
        showEnrollmentStep();
        signInMessage.textContent =
          "Signed in with Civitai. Supabase enrollment is disabled in this local preview. The workspace stays locked until enrollment is verified.";
      } else if (!bootstrap.identityConfigured)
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

function showEnrollmentStep(): void {
  element("welcome-step").textContent = "Civitai verified";
  element("welcome-title").textContent = "Waiting for Discovery enrollment";
  element("welcome-intro").textContent =
    "Your settings and private apps stay locked until Discovery verifies enrollment.";
}

function mountWorkspace(): void {
  const openData = createDataPanel(request);
  document.body.classList.add("authenticated-workspace");
  let activePage: PageId = "overview";
  const layout =
    new URLSearchParams(location.search).get("layout") === "stacked"
      ? "stack"
      : "tabs";
  const navigation = element("navigation");
  if (layout === "tabs") {
    const updateNavigationBackground = () =>
      navigation.toggleAttribute(
        "data-scrolled",
        scrollY > 0 && navigation.getBoundingClientRect().top <= 0,
      );
    window.addEventListener("scroll", updateNavigationBackground, {
      passive: true,
    });
  }
  const nav = buildNavigation(
    navigation,
    (id) => open(id, true),
    layout,
    (id) => {
      open("apps", false, id);
    },
  );
  const fieldNotes = element<HTMLButtonElement>("account-field-notes");
  fieldNotes.addEventListener("click", () =>
    open("apps", false, "field-notes"),
  );
  const apps = createAppPanel(
    request,
    (rows) => {
      nav.apps(rows);
      fieldNotes.hidden = !rows.some((row) => row.id === "field-notes");
    },
    (id) => {
      if (activePage !== "apps") return;
      nav.select("apps", id);
      if (id === "field-notes") fieldNotes.setAttribute("aria-current", "page");
      else fieldNotes.removeAttribute("aria-current");
      element("apps").toggleAttribute("data-showing-app", !!id);
      if (id) sessionStorage.setItem("discovery-app", id);
      else sessionStorage.removeItem("discovery-app");
    },
    announceContentChange,
  );
  function open(active: PageId, focus: boolean, app?: string): void {
    apps.capture();
    setAccountOpen(false);
    if (active !== "apps") apps.leave();
    activePage = active;
    for (const page of pages) element(page.id).hidden = active !== page.id;
    nav.select(active, app);
    if (active !== "apps" || app !== "field-notes")
      fieldNotes.removeAttribute("aria-current");
    element("apps").toggleAttribute("data-showing-app", !!app);
    sessionStorage.setItem("discovery-page", active);
    if (focus) {
      const heading = element(active).querySelector("h2");
      heading?.setAttribute("tabindex", "-1");
      heading?.focus();
    }
    if (active === "settings") void loadSettings();
    else if (active === "data") openData();
    else if (active === "diagnostics") void loadDiagnostics();
    else if (active === "apps") {
      if (app) void apps.open(app);
      else apps.load();
    }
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
  const initialApp = sessionStorage.getItem("discovery-app") ?? "";
  open(
    isPageId(initial) ? initial : "overview",
    false,
    initial === "apps" && /^[a-z][a-z0-9-]{2,39}$/.test(initialApp)
      ? initialApp
      : undefined,
  );
  void apps.refresh().catch(() => undefined);
  window.addEventListener(
    "discovery-registry-change",
    () => void apps.refresh().catch(() => undefined),
  );
  if (initial !== "settings") {
    void request<Settings>("/api/settings")
      .then(applyPreferences)
      .catch(() => undefined);
  }
}

void boot();
