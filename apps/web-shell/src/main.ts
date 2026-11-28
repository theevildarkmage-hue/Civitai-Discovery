import {
  buildNavigation,
  isPageId,
  pages,
  startupDestination,
  type PageId,
} from "./navigation";
import { createDataPanel } from "./data";
import { createAppPanel, type Registry } from "./apps";
import { RequestError } from "./request-error";
import { mountCoreUpdate } from "./core-update";
import { clearGallerySelections } from "./gallery-session";
import { beginReadingSession } from "./reading-session";
import { confirmAction } from "../../../packages/sdk/src/action-confirmation";
import {
  accountContentSummary,
  type AccountContentStatus,
} from "../../../packages/sdk/src/account-content-summary";
import {
  addCapturePanel,
  captureFields,
  type CaptureState,
} from "../../../packages/sdk/src/capture-schedule";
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
  collection_auto: boolean;
  collection_minute: number | null;
  detail_video_sound: boolean;
  check_for_updates: boolean;
  hide_high_volume_creators: boolean;
  high_volume_threshold: 50 | 100 | 150 | 200;
  apply_account_filters: boolean;
  apply_artwork_filters: boolean;
  apply_tag_filters: boolean;
};
type Settings = { revision: number; values: Preferences; listenerMode: string };
type Diagnostics = {
  events: { code: string; at: string }[];
  safeMode: boolean;
  bootReceiptDamaged: boolean;
  optionalStorageUnavailable: boolean;
  archiveRecovery: boolean;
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
          path.startsWith("/api/app-gallery-decorations?") ||
          (path.startsWith("/api/app-community?") && path.includes("&notice="))
        ? 12_000
        : path === "/api/legacy-viewing"
          ? 35_000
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
          response.status,
        );
    }
    throw new RequestError(
      typeof reason === "string" ? reason : "Request could not be completed.",
      undefined,
      response.status,
    );
  }
  return payload as T;
}

let settings: Settings | undefined;
let diagnostics: Diagnostics | undefined;
const form = element<HTMLFormElement>("settings-form");
const autoUpdates = element<HTMLInputElement>("check-for-updates");
const configureUpdates = mountCoreUpdate(
  element<HTMLDetailsElement>("core-update-panel"),
  request,
);
let managedUpdates = false;
const save = form.querySelector<HTMLButtonElement>('button[type="submit"]')!;
const reload = element<HTMLButtonElement>("reload-settings");
const closeLocalApp = element<HTMLButtonElement>("close-local-app");
const settingsMessage = element("settings-message");
const settingsLoading = element("settings-loading");
closeLocalApp.addEventListener("click", () =>
  confirmAction(form, closeLocalApp, {
    title: "Close Civitai Discovery",
    description:
      "Close this local installation. Unsaved settings changes will not be saved.",
    confirm: "Close app",
    pending: "Asking the local app to close.",
    failure: "Could not confirm that the app is closing.",
    apply: async () => {
      const result = await request<{ closing: boolean }>(
        "/api/local-shutdown",
        {
          confirmation: "close-local-app",
        },
      );
      if (!result.closing) throw new Error("App close was not confirmed");
      closeLocalApp.disabled = true;
      save.disabled = true;
      reload.disabled = true;
      settingsMessage.textContent =
        "Discovery is closing. You can close this browser tab.";
    },
  }),
);
const theme = element<HTMLSelectElement>("theme");
const port = element<HTMLInputElement>("port");
const capture = captureFields();
element("collection-controls").append(capture.root);
const playbackSound = element<HTMLInputElement>("detail-video-sound");
const hideHighVolume = element<HTMLInputElement>("hide-high-volume-creators");
const highVolumeLimit = element<HTMLSelectElement>("high-volume-threshold");
hideHighVolume.addEventListener("change", () => {
  highVolumeLimit.disabled = !hideHighVolume.checked;
});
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
const networkSharing = element<HTMLDetailsElement>("network-sharing");
const networkStatus = element("network-shared-status");
const shareControls = element("network-share-controls");
const shareAddress = element<HTMLInputElement>("network-share-address");
const copyNetwork = element<HTMLButtonElement>("network-copy");
const copyStatus = element("network-copy-status");
const localNetworkGuide = element("network-local-guide");
let networkLookup = 0;

networkSharing.addEventListener("toggle", () => {
  const current = ++networkLookup;
  shareControls.hidden = true;
  copyStatus.textContent = "";
  localNetworkGuide.hidden = true;
  shareAddress.value = "";
  if (!networkSharing.open) return;
  networkStatus.textContent = "Checking the current listener.";
  void request<{ mode: string; shareOrigin: string | null }>(
    "/api/network-sharing",
  )
    .then(({ mode, shareOrigin }) => {
      if (current !== networkLookup) return;
      if (mode === "loopback" && shareOrigin === null) {
        networkStatus.textContent = "Only this device can open Discovery.";
        localNetworkGuide.hidden = false;
        return;
      }
      if ((mode === "tls" || mode === "proxy") && shareOrigin === null) {
        networkStatus.textContent =
          "The HTTPS listener has no address that another device can open.";
        localNetworkGuide.hidden = false;
        return;
      }
      if (
        (mode !== "tls" && mode !== "proxy") ||
        typeof shareOrigin !== "string"
      )
        throw new Error("Address unavailable");
      const address = new URL(shareOrigin);
      if (
        address.protocol !== "https:" ||
        address.origin !== shareOrigin ||
        address.origin !== location.origin
      )
        throw new Error("Address unavailable");
      networkStatus.textContent =
        mode === "tls"
          ? "Internal HTTPS is configured on this installation."
          : "Internal HTTPS is configured through a reverse proxy.";
      shareAddress.value = address.href;
      shareControls.hidden = false;
    })
    .catch(() => {
      if (current === networkLookup)
        networkStatus.textContent =
          "The current sharing address could not be verified.";
    });
});

copyNetwork.addEventListener("click", async () => {
  const value = shareAddress.value;
  const current = networkLookup;
  if (!value || shareControls.hidden) return;
  try {
    await navigator.clipboard.writeText(value);
    if (current === networkLookup) copyStatus.textContent = "Address copied.";
  } catch {
    if (current !== networkLookup) return;
    shareAddress.focus();
    shareAddress.select();
    copyStatus.textContent =
      "Clipboard access is unavailable. Copy the selected address.";
  }
});
const contentSummary = accountContentSummary(
  (refresh) =>
    request<AccountContentStatus>(
      "/api/content-controls",
      refresh ? {} : undefined,
    ),
  announceContentChange,
);
contentSummary.bind({
  root: contentPanel,
  status: contentStatus,
  refresh: importContent,
});
loadArtworkAppearance();
function announceContentChange(): void {
  announcePreferenceChange("discovery-content-change");
}
function announcePreferenceChange(key: string): void {
  window.dispatchEvent(new Event(key));
  try {
    localStorage.setItem(key, String(Date.now()));
  } catch {
    // The settings commit and this tab still work without browser storage.
  }
}
window.addEventListener("storage", (event) => {
  if (
    event.key === "discovery-content-change" ||
    event.key === "discovery-gallery-preferences"
  ) {
    window.dispatchEvent(new Event(event.key));
  }
  if (event.key === "discovery-preferences-revision") {
    void request<Settings>("/api/settings")
      .then(applyPreferences)
      .catch(() => undefined);
  }
});
const levelInputs = [
  ...form.querySelectorAll<HTMLInputElement>('input[name="rating"]'),
];

let preferenceRevision = -1;
let settingsBusy = false;

function setSettingsEditable(editable: boolean): void {
  for (const control of [
    theme,
    port,
    playbackSound,
    autoUpdates,
    hideHighVolume,
    accountFilter,
    artworkFilter,
    tagFilter,
    ...levelInputs,
  ])
    control.disabled = !editable;
  highVolumeLimit.disabled = !editable || !hideHighVolume.checked;
  capture.setEditable(editable);
  save.disabled = !editable;
}
setSettingsEditable(false);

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

async function loadSettings(returnFocus = false): Promise<void> {
  if (settingsBusy) return;
  settingsBusy = true;
  form.setAttribute("aria-busy", "true");
  setSettingsEditable(false);
  settingsLoading.hidden = false;
  settingsMessage.textContent = "";
  clearPortError();
  reload.disabled = true;
  try {
    settings = await request<Settings>("/api/settings");
    theme.value = settings.values.theme;
    port.value = String(settings.values.port);
    capture.apply({
      enabled: settings.values.collection_auto,
      hours: settings.values.collection_hours,
      coverage: settings.values.collection_coverage,
      minute: settings.values.collection_minute,
    });
    playbackSound.checked = settings.values.detail_video_sound;
    autoUpdates.checked = settings.values.check_for_updates;
    configureUpdates(managedUpdates);
    hideHighVolume.checked = settings.values.hide_high_volume_creators;
    highVolumeLimit.value = String(settings.values.high_volume_threshold);
    for (const input of levelInputs) {
      input.checked = settings.values.preview_ratings.includes(input.value);
    }
    accountFilter.checked = settings.values.apply_account_filters;
    artworkFilter.checked = settings.values.apply_artwork_filters;
    tagFilter.checked = settings.values.apply_tag_filters;
    void contentSummary.load();
    applyPreferences(settings);
    settingsMessage.textContent = "";
  } catch (error) {
    settings = undefined;
    settingsMessage.textContent =
      error instanceof RequestError &&
      error.code === "settings-read-unavailable"
        ? error.message
        : "Settings could not be loaded.";
  } finally {
    settingsLoading.hidden = true;
    settingsBusy = false;
    form.removeAttribute("aria-busy");
    setSettingsEditable(settings !== undefined);
    reload.disabled = false;
    if (
      returnFocus &&
      document.activeElement === document.body &&
      !form.closest("[hidden]")
    )
      reload.focus({ preventScroll: true });
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!settingsBusy && settings) void saveSettings(settings);
});
reload.addEventListener("click", () => void loadSettings(true));

async function saveSettings(snapshot: Settings): Promise<void> {
  const focused = document.activeElement;
  settingsBusy = true;
  form.setAttribute("aria-busy", "true");
  setSettingsEditable(false);
  reload.disabled = true;
  clearPortError();
  settingsMessage.textContent = "";
  const selected = levelInputs
    .filter((input) => input.checked)
    .map((input) => input.value);
  try {
    const collection = capture.values();
    settings = await request<Settings>("/api/settings", {
      revision: snapshot.revision,
      values: {
        theme: theme.value,
        port: port.valueAsNumber,
        preview_ratings: selected,
        collection_hours: collection.hours,
        collection_coverage: collection.coverage,
        collection_auto: collection.enabled,
        collection_minute: collection.minute,
        detail_video_sound: playbackSound.checked,
        check_for_updates: autoUpdates.checked,
        hide_high_volume_creators: hideHighVolume.checked,
        high_volume_threshold: Number(highVolumeLimit.value),
        apply_account_filters: accountFilter.checked,
        apply_artwork_filters: artworkFilter.checked,
        apply_tag_filters: tagFilter.checked,
      },
    });
    applyPreferences(settings);
    settingsMessage.textContent = "Settings saved.";
    configureUpdates(managedUpdates);
    void contentSummary.load();
    const { values } = settings;
    if (
      values.preview_ratings.join() !==
        snapshot.values.preview_ratings.join() ||
      values.apply_account_filters !== snapshot.values.apply_account_filters ||
      values.apply_artwork_filters !== snapshot.values.apply_artwork_filters ||
      values.apply_tag_filters !== snapshot.values.apply_tag_filters
    )
      announceContentChange();
    else if (
      values.hide_high_volume_creators !==
        snapshot.values.hide_high_volume_creators ||
      values.high_volume_threshold !== snapshot.values.high_volume_threshold
    )
      announcePreferenceChange("discovery-gallery-preferences");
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
    } else {
      settingsMessage.textContent =
        error instanceof Error ? error.message : "Settings could not be saved.";
    }
  } finally {
    settingsBusy = false;
    form.removeAttribute("aria-busy");
    setSettingsEditable(settings !== undefined);
    if (port.getAttribute("aria-invalid") === "true") port.focus();
    else if (
      focused instanceof HTMLElement &&
      form.contains(focused) &&
      document.activeElement === document.body &&
      !form.closest("[hidden]")
    )
      focused.focus({ preventScroll: true });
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
    safe.disabled =
      diagnostics.bootReceiptDamaged ||
      diagnostics.optionalStorageUnavailable ||
      diagnostics.archiveRecovery;
    if (diagnostics.bootReceiptDamaged)
      diagnosticsSummary.textContent +=
        " The saved boot receipt could not be read. Repair or recover it locally, then restart Discovery.";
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
const dismissSignInError = element<HTMLButtonElement>("dismiss-sign-in-error");
let signInContext = "";
const offlineCloud = element("offline-cloud");
const retrySeconds = [36, 66, 126, 306, 906];

type Bootstrap = {
  authenticated: boolean;
  identityConfigured: boolean;
  readingScope?: string;
  cloud: string;
  blocked: string;
  settingsRecovery?: boolean;
  optionalStorageUnavailable?: boolean;
  archiveRecovery?: boolean;
  canCloseLocalApp?: boolean;
  canUpdateCore?: boolean;
  build?: { version: string; channel: "stable" | "preview" };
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
        current.blocked !== previous.blocked ||
        current.readingScope !== previous.readingScope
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

function setSignInMessage(message: string, error = false): void {
  signInMessage.textContent = message;
  dismissSignInError.hidden = !error;
}

dismissSignInError.addEventListener("click", () => {
  setSignInMessage(signInContext);
  const here = new URL(location.href);
  if (here.searchParams.get("signin") === "failed") {
    here.searchParams.delete("signin");
    history.replaceState(history.state, "", here);
  }
  if (!signIn.hidden) signIn.focus();
  else if (!cancelSignIn.hidden) cancelSignIn.focus();
});

async function startSignIn() {
  signIn.disabled = true;
  setSignInMessage(
    signIn.textContent === "Continue enrollment"
      ? "Opening Civitai to confirm enrollment\u2026"
      : "Opening Civitai sign-in\u2026",
  );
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
    setSignInMessage(
      error instanceof Error ? error.message : "Sign-in could not start.",
      true,
    );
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
    const reply = (await result.json()) as { outcome?: string };
    const unmatched =
      result.status === 409 && reply.outcome === "no-matching-session";
    if (
      !unmatched &&
      (!result.ok ||
        !["withdrawn", "pending-canceled"].includes(reply.outcome ?? ""))
    )
      throw new Error("Sign-out failed.");
    beginReadingSession();
    clearGallerySelections();
    sessionStorage.removeItem("discovery-page");
    location.replace(unmatched ? "/?signout=unmatched" : "/");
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
    statusElement.textContent =
      new URLSearchParams(location.search).get("signout") === "unmatched"
        ? "No matching sign-in was found in this browser. Discovery could not sign out the saved account."
        : "Local server is running";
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
    const recovery = element("optional-storage-recovery");
    recovery.hidden =
      bootstrap.optionalStorageUnavailable !== true &&
      bootstrap.archiveRecovery !== true;
    if (bootstrap.archiveRecovery)
      recovery.textContent =
        "The local archive could not be opened. Sign in and open Storage to restore a verified backup. Existing files are kept.";
    if (bootstrap.build) {
      element("app-version").textContent = bootstrap.build.version;
      element("build-caption").textContent =
        bootstrap.build.channel === "stable"
          ? "Unofficial companion · Stable release"
          : "Unofficial companion · Preview release";
    }
    closeLocalApp.hidden =
      !bootstrap.authenticated || bootstrap.canCloseLocalApp !== true;
    managedUpdates =
      bootstrap.authenticated && bootstrap.canUpdateCore === true;
    configureUpdates(managedUpdates);
    if (bootstrap.settingsRecovery) {
      document.documentElement.dataset.theme = "system";
      element("welcome").hidden = false;
      element("welcome-step").textContent = "Local recovery";
      element("welcome-title").textContent = "Settings need recovery";
      element("welcome-intro").textContent =
        "Discovery couldn’t read your saved settings. Sign-in and collection are paused.";
      setSignInMessage(
        "Restore a valid settings file and restart Discovery. Your settings and archive have not been replaced.",
      );
      loading.hidden = true;
      return;
    }
    beginReadingSession(
      bootstrap.authenticated ? bootstrap.readingScope : undefined,
      bootstrap.authenticated,
    );
    if (bootstrap.authenticated === true) {
      const [preferences, registry] = await Promise.all([
        request<Settings>("/api/settings").catch(() => undefined),
        request<Registry>("/api/apps").catch(() => undefined),
      ]);
      if (preferences) applyPreferences(preferences);
      history.scrollRestoration = "manual";
      account.hidden = false;
      element("account-name").textContent =
        bootstrap.account?.name ?? "Local account";
      element("account-initial").textContent =
        Array.from(bootstrap.account?.name?.trim() ?? "")[0]?.toUpperCase() ??
        "?";
      if (bootstrap.account?.avatar) accountAvatar.src = "/api/account/avatar";
      mountWorkspace(registry, bootstrap.archiveRecovery === true);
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
      if (bootstrap.blocked === "civitai-unavailable")
        signInContext =
          "Civitai is unavailable. Local features require a connection.";
      else if (bootstrap.blocked === "verification-required")
        signInContext =
          "Your verification expired or was revoked. Sign in again.";
      else if (bootstrap.blocked === "enrollment-pending") {
        signIn.hidden = true;
        showEnrollmentStep();
        signInContext =
          "Signed in with Civitai. Discovery enrollment is temporarily unavailable. We’ll retry automatically. Your workspace will open after enrollment is verified.";
      } else if (bootstrap.blocked === "enrollment-ready") {
        showEnrollmentStep();
        signIn.textContent = "Continue enrollment";
        signInContext =
          "Civitai sign-in succeeded. Discovery is available again and needs fresh Civitai confirmation to finish enrollment.";
      } else if (bootstrap.blocked === "enrollment-disabled") {
        signIn.hidden = true;
        showEnrollmentStep();
        signInContext =
          "Signed in with Civitai. Supabase enrollment is disabled in this local preview. The workspace stays locked until enrollment is verified.";
      } else if (!bootstrap.identityConfigured)
        signInContext = "The installer has not configured Civitai sign-in.";
      if (wasRejected)
        setSignInMessage("Sign-in did not complete. Try again.", true);
      else {
        setSignInMessage(signInContext);
        if (bootstrap.blocked === "enrollment-ready") void startSignIn();
      }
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

function mountWorkspace(
  registry: Registry | undefined,
  archiveRecovery: boolean,
): void {
  const openData = createDataPanel(request, archiveRecovery);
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
    contentSummary.addProfilePanel,
    (section) =>
      addCapturePanel(section, {
        load: () => request<CaptureState>("/api/capture"),
        save: (revision, values) =>
          request<CaptureState>("/api/capture", { revision, values }),
        run: async () => {
          await request("/api/data", { action: "refresh" });
        },
        updated: () => {
          try {
            localStorage.setItem(
              "discovery-preferences-revision",
              String(Date.now()),
            );
          } catch {
            // The same installation has saved the settings even without browser storage.
          }
        },
        storage: () => open("data", true),
        diagnostics: () => open("diagnostics", true),
      }),
    () => open("settings", true),
  );
  function open(
    active: PageId,
    focus: boolean,
    app?: string,
    startup = false,
  ): void {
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
      if (app) void apps.open(app, !startup);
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
  const start = startupDestination(initial, initialApp, registry);
  open(start.page, false, start.app, true);
  if (start.page !== "apps" || start.app)
    void apps.refresh(registry).catch(() => undefined);
  window.addEventListener(
    "discovery-registry-change",
    () => void apps.refresh().catch(() => undefined),
  );
}

void boot();
