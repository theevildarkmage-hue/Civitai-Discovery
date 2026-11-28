import {
  archiveDuplicates,
  type DuplicateReport,
} from "../../../packages/sdk/src/archive-duplicates";
import {
  archiveIntegrity,
  type IntegrityReport,
} from "../../../packages/sdk/src/archive-integrity";
import {
  legacyArchivePanel,
  type ImportState,
} from "../../../packages/sdk/src/legacy-archive";
import { confirmAction } from "../../../packages/sdk/src/action-confirmation";

type DataDay = {
  day: string;
  feeds: number;
  complete: number;
  paused: number;
  pages: number;
  dayComplete: boolean;
};
type ArchiveState = {
  records: number;
  days: DataDay[];
  backups: string[];
  notices: string[];
  collectionActive: boolean;
  archiveRecovery?: "required" | "restored";
};
type SeenTransfer = {
  available: boolean;
  phase?: "idle" | "preview" | "complete";
  ticket?: string;
  counts?: { creatorDays: number; unreliableRows: number };
  imported?: number;
};
type PreferenceTransfer = {
  available?: boolean;
  phase?: "preview" | "complete";
  ticket?: string;
  preferenceCount?: number;
  collectionConsentRequired?: boolean;
  applied?: boolean;
};
type CacheTransfer = {
  available?: boolean;
  phase?: "preview" | "complete";
  ticket?: string;
  counts?: {
    followerCounts: number;
    hiddenCreators: number;
    hiddenArtwork: number;
    hiddenTags: number;
    rebuildTaste: boolean;
    rebuildFollows: boolean;
  };
  rebuildTimeMachine?: boolean;
  importedFollowers?: number;
  installedRestrictions?: boolean;
};

type RequestJson = <T>(
  path: string,
  body?: unknown,
  options?: { signal?: AbortSignal },
) => Promise<T>;

function control<T extends HTMLElement = HTMLElement>(id: string): T {
  const item = document.getElementById(id);
  if (!item) throw new Error("Missing archive control");
  return item as T;
}

export function createDataPanel(
  request: RequestJson,
  archiveRecovery: boolean,
): () => void {
  const panel = control("data");
  const hashes = archiveDuplicates((day, segment, signal) => {
    const params = new URLSearchParams({ segment });
    if (day) params.set("day", day);
    return request<DuplicateReport>(
      `/api/data/duplicates?${params}`,
      undefined,
      { signal },
    );
  });
  panel.append(hashes.panel);
  window.addEventListener("discovery-content-change", hashes.invalidate);
  const status = control("archive-status");
  const feedback = control("archive-feedback");
  const coverage = control("archive-coverage");
  const dates = control<HTMLInputElement>("archive-day");
  const retentionDate = control<HTMLInputElement>("retention-day");
  const backup = control<HTMLSelectElement>("backup-select");
  const confirm = control<HTMLInputElement>("restore-confirm");
  const removeConfirm = control<HTMLInputElement>("remove-confirm");
  const notice = control("archive-notice");
  const actions = [
    ...panel.querySelectorAll<HTMLButtonElement>("button[data-operation]"),
  ];
  if (archiveRecovery) {
    for (const section of panel.querySelectorAll<HTMLElement>(
      "[data-unavailable-in-recovery]",
    )) {
      section.hidden = true;
    }
    for (const button of actions) button.disabled = true;
  }
  let loading = false;
  let busy = false;
  let timer: number | undefined;
  const migration = legacyArchivePanel({
    read: () => request<ImportState>("/api/legacy-archive"),
    command: (action) => request<ImportState>("/api/legacy-archive", action),
    changed: () => {
      hashes.invalidate();
      window.dispatchEvent(new Event("discovery-content-change"));
      void load();
    },
  });
  panel.append(migration.root);
  migration.root.hidden = hashes.panel.hidden = archiveRecovery;
  const preferences = control("legacy-preferences");
  const prefsStatus = control("legacy-preferences-status");
  const prefsPreview = control<HTMLButtonElement>("legacy-preferences-preview");
  const prefsApply = control<HTMLButtonElement>("legacy-preferences-apply");
  const prefsSchedule = control("legacy-collection-consent");
  const prefsConsent = control<HTMLInputElement>("legacy-collection-enable");
  let preferenceTicket: string | undefined;
  prefsPreview.addEventListener("click", async () => {
    preferenceTicket = undefined;
    prefsApply.hidden = prefsSchedule.hidden = true;
    prefsConsent.checked = false;
    prefsPreview.disabled = true;
    prefsStatus.textContent = "Preparing the preferences preview…";
    try {
      const ready = await request<PreferenceTransfer>(
        "/api/legacy-preferences",
        { action: "preview" },
      );
      preferenceTicket = ready.ticket;
      prefsStatus.textContent = `${ready.preferenceCount ?? 0} portable preferences. Nothing has been saved.`;
      prefsApply.hidden = !ready.preferenceCount || !preferenceTicket;
      prefsSchedule.hidden = ready.collectionConsentRequired !== true;
    } catch (error) {
      prefsStatus.textContent =
        error instanceof Error
          ? error.message
          : "The preferences preview is unavailable.";
    } finally {
      prefsPreview.disabled = false;
    }
  });
  prefsApply.addEventListener("click", () => {
    const proof = preferenceTicket;
    if (!proof) return;
    const enable = !prefsSchedule.hidden && prefsConsent.checked;
    confirmAction(preferences, prefsApply, {
      title: "Import the v3 preferences?",
      description:
        "Apply these supported choices to this installation. The original profile will remain unchanged.",
      confirm: "Import choices",
      pending: "Saving portable preferences…",
      failure: "The preferences were not imported. Preview them again.",
      apply: async () => {
        const state = await request<PreferenceTransfer>(
          "/api/legacy-preferences",
          {
            action: "apply",
            ticket: proof,
            enable_collection: enable,
          },
        );
        if (state.phase !== "complete")
          throw new Error("Transfer not confirmed");
        preferenceTicket = undefined;
        prefsSchedule.hidden = prefsApply.hidden = true;
        prefsStatus.textContent = state.applied
          ? "The v3 preferences were imported."
          : "These preferences were already imported.";
        window.dispatchEvent(new Event("discovery-content-change"));
      },
      fallback: () => prefsPreview,
    });
  });
  const viewing = control("legacy-viewing");
  const viewingStatus = control("legacy-viewing-status");
  const viewingPreview = control<HTMLButtonElement>("legacy-viewing-preview");
  const viewingMerge = control<HTMLButtonElement>("legacy-viewing-merge");
  let viewingProof: string | undefined;
  const visits = (count: number): string =>
    `${count} creator ${count === 1 ? "visit" : "visits"}`;
  function showViewing(state: SeenTransfer): void {
    viewing.hidden = !state.available;
    viewingProof = state.phase === "preview" ? state.ticket : undefined;
    viewingMerge.hidden = !viewingProof || !state.counts?.creatorDays;
    viewingStatus.textContent =
      state.phase === "complete"
        ? `Imported ${visits(state.imported ?? 0)}. Existing viewing history was kept.`
        : state.counts
          ? `Eligible: ${visits(state.counts.creatorDays)}. ${state.counts.unreliableRows} unreliable ${state.counts.unreliableRows === 1 ? "row" : "rows"} will not be imported.`
          : "Preview before importing. Artwork-level viewing history and credentials are not transferred.";
  }
  viewingPreview.addEventListener("click", async () => {
    viewingPreview.disabled = true;
    viewingProof = undefined;
    viewingMerge.hidden = true;
    viewingStatus.textContent =
      "Preparing the read-only viewing history preview…";
    try {
      showViewing(
        await request<SeenTransfer>("/api/legacy-viewing", {
          action: "preview",
        }),
      );
    } catch (error) {
      viewingStatus.textContent =
        error instanceof Error
          ? error.message
          : "Viewing history preview unavailable.";
    } finally {
      viewingPreview.disabled = false;
    }
  });
  viewingMerge.addEventListener("click", () => {
    const ticket = viewingProof;
    if (!ticket) return;
    confirmAction(viewing, viewingMerge, {
      title: "Import the v3 viewing history?",
      description:
        "Add the verified creator visits to the current account. The original v3 profile will not be changed.",
      confirm: "Import visits",
      pending: "Importing creator visits…",
      failure:
        "No viewing history change was confirmed. Prepare a new preview and try again.",
      apply: async () => {
        const state = await request<SeenTransfer>("/api/legacy-viewing", {
          action: "merge",
          ticket,
        });
        if (state.phase !== "complete") throw new Error("Import not confirmed");
        showViewing(state);
        window.dispatchEvent(new Event("discovery-content-change"));
      },
      fallback: () => viewingPreview,
    });
  });
  const caches = control("legacy-caches");
  const cachesStatus = control("legacy-caches-status");
  const cachesRebuild = control("legacy-caches-rebuild");
  const cachesPreview = control<HTMLButtonElement>("legacy-caches-preview");
  const cachesFollowers = control<HTMLButtonElement>("legacy-caches-followers");
  const cachesExclusions = control<HTMLButtonElement>(
    "legacy-caches-restrictions",
  );
  let cachesProof: string | undefined;
  cachesPreview.addEventListener("click", async () => {
    cachesProof = undefined;
    cachesPreview.disabled =
      cachesFollowers.hidden =
      cachesExclusions.hidden =
        true;
    cachesStatus.textContent = "Preparing the read-only cache preview…";
    try {
      const ready = await request<CacheTransfer>("/api/legacy-caches", {
        action: "preview",
      });
      cachesProof = ready.ticket;
      const counts = ready.counts;
      if (!counts || !cachesProof)
        throw new Error("No cache preview was confirmed.");
      cachesStatus.textContent = `${counts.followerCounts} follower counts, ${counts.hiddenCreators} hidden creators, ${counts.hiddenArtwork} hidden artworks, and ${counts.hiddenTags} hidden tags.`;
      cachesFollowers.hidden = !counts.followerCounts;
      cachesExclusions.hidden = !(
        counts.hiddenCreators ||
        counts.hiddenArtwork ||
        counts.hiddenTags
      );
      const rebuild = [];
      if (counts.rebuildTaste) rebuild.push("taste analysis");
      if (counts.rebuildFollows) rebuild.push("follow authority");
      if (ready.rebuildTimeMachine)
        rebuild.push("Time Machine positions without a verified owner");
      cachesRebuild.textContent = rebuild.length
        ? `Rebuilt from the current account: ${rebuild.join(", ")}. The original data is not changed.`
        : "";
    } catch (error) {
      cachesStatus.textContent =
        error instanceof Error ? error.message : "Cache preview unavailable.";
      cachesRebuild.textContent = "";
    } finally {
      cachesPreview.disabled = false;
    }
  });
  for (const [action, button] of [
    ["followers", cachesFollowers],
    ["restrictions", cachesExclusions],
  ] as const) {
    button.addEventListener("click", () => {
      const ticket = cachesProof;
      if (!ticket) return;
      const followers = action === "followers";
      confirmAction(caches, button, {
        title: followers
          ? "Keep the v3 follower counts?"
          : "Keep the v3 cached exclusions?",
        description: followers
          ? "Keep old counts for display until they can be refreshed. Current observations are preserved."
          : "Keep restrictive rules until a current Civitai refresh. Existing verified rules will not be replaced.",
        confirm: "Keep cache",
        pending: "Saving the scoped cache…",
        failure: "The cache was not imported. Preview the local profile again.",
        apply: async () => {
          const saved = await request<CacheTransfer>("/api/legacy-caches", {
            action,
            ticket,
          });
          if (saved.phase !== "complete")
            throw new Error("Cache import not confirmed");
          cachesStatus.textContent = followers
            ? `Kept ${saved.importedFollowers ?? 0} new cached follower counts.`
            : saved.installedRestrictions
              ? "The v3 exclusions are kept as stale restrictions."
              : "Existing verified restrictions were kept.";
          if (!followers)
            window.dispatchEvent(new Event("discovery-content-change"));
        },
      });
    });
  }
  const integrity = archiveIntegrity({
    review: (scope, signal) =>
      request<IntegrityReport>(
        `/api/data/integrity?${new URLSearchParams(scope)}`,
        undefined,
        { signal },
      ),
    apply: (scope) =>
      request<IntegrityReport>("/api/data/integrity", {
        ...scope,
        confirmed: true,
      }),
    changed: () => {
      window.dispatchEvent(new Event("discovery-content-change"));
      void load();
    },
  });
  panel.append(integrity.panel);
  integrity.panel.hidden = archiveRecovery;

  async function choose(
    action: string,
    button: HTMLButtonElement,
  ): Promise<void> {
    if (busy) return;
    (button.closest(".actions") ?? button).after(feedback);
    const selected = backup.value;
    if (action === "restore" && (!selected || !confirm.checked)) {
      feedback.textContent =
        "Select a backup and confirm that it replaces the current archive.";
      return;
    }
    if (action === "delete-backup" && (!selected || !removeConfirm.checked)) {
      feedback.textContent =
        "Confirm permanent deletion of the selected backup.";
      return;
    }
    if (action === "retention-preview" && !retentionDate.value) {
      feedback.textContent = "Choose a cutoff date.";
      return;
    }
    busy = true;
    for (const button of actions) button.disabled = true;
    try {
      const payload =
        action === "refresh"
          ? { day: dates.value || null }
          : action === "retention-preview"
            ? { day: retentionDate.value }
            : action === "restore" || action === "delete-backup"
              ? { name: selected, confirmation: selected }
              : {};
      const result = await request<{
        queued?: number;
        paused?: number;
        backup?: string;
        matched?: number;
        restored?: boolean;
        restartRequired?: boolean;
        deleted?: boolean;
      }>("/api/data", { action, ...payload });
      if (result.queued !== undefined)
        feedback.textContent =
          "Collection queued. Incomplete periods stay visible.";
      else if (result.paused !== undefined)
        feedback.textContent = `Paused ${result.paused} feed checkpoints.`;
      else if (result.backup) feedback.textContent = "Local backup saved.";
      else if (result.restored)
        feedback.textContent = result.restartRequired
          ? "Verified backup restored. Restart Discovery to reopen the archive."
          : "Archive restored.";
      else if (result.deleted)
        feedback.textContent =
          "Backup deleted. The current archive was not changed.";
      else if (result.matched !== undefined)
        feedback.textContent = `${result.matched} matching records. Nothing was deleted.`;
      confirm.checked = false;
      removeConfirm.checked = false;
    } catch (error) {
      feedback.textContent =
        error instanceof Error ? error.message : "This data action failed.";
    } finally {
      for (const button of actions) button.disabled = false;
      busy = false;
      await load();
    }
  }

  for (const button of actions) {
    button.addEventListener("click", () => {
      const action = button.dataset.operation;
      if (action) void choose(action, button);
    });
  }

  async function load(): Promise<void> {
    if (timer !== undefined) window.clearTimeout(timer);
    if (panel.hidden || loading) return;
    loading = true;
    try {
      const result = await request<ArchiveState>("/api/data");
      for (const button of actions) {
        button.disabled =
          busy ||
          (result.archiveRecovery !== undefined &&
            (result.archiveRecovery === "restored" ||
              button.dataset.operation !== "restore" ||
              result.backups.length === 0));
      }
      notice.hidden = result.notices.length === 0;
      notice.textContent = result.notices.includes("coverage-bounds")
        ? "A saved period has incorrect Chicago boundaries. Use Archive integrity to check and repair it."
        : result.notices.includes("capture-volume-unverified")
          ? "Civitai returned unusually few records for a saved period. Discovery will verify again without deleting artwork."
          : result.notices.includes("history-window")
            ? "Civitai did not return a dated listing for one or more saved periods. Try a newer date."
            : result.notices.includes("retired-listing-cursor")
              ? "Civitai retired a listing cursor. Use Collect or resume to reopen that period and retain saved artwork."
              : result.notices.includes("provider-backoff")
                ? "Civitai asked Discovery to slow down. Collection will retry from its checkpoint."
                : "Some feeds did not cover the full period. Saved records are kept. Use Collect or resume to retry.";
      const text =
        result.archiveRecovery === "restored"
          ? "The verified backup is ready. Restart Discovery."
          : result.archiveRecovery === "required"
            ? "Archive unavailable. Select a saved backup to restore it."
            : `${result.records.toLocaleString()} metadata records · ${result.collectionActive ? "Collecting" : "Idle"}`;
      if (status.textContent !== text) status.textContent = text;
      coverage.replaceChildren();
      if (!result.days.length) {
        const message = document.createElement("p");
        message.textContent = result.archiveRecovery
          ? "Collection and optional apps are paused during archive recovery."
          : "No collection periods yet.";
        coverage.append(message);
      }
      for (const day of result.days) {
        const row = document.createElement("p");
        row.className = "archive-row";
        const coverageState =
          day.feeds === 0
            ? "Not collected for selected ratings"
            : day.dayComplete
              ? "Complete"
              : "Incomplete";
        row.textContent = `${day.day} · ${coverageState} · ${day.complete}/${day.feeds} feeds · ${day.paused} paused`;
        coverage.append(row);
      }
      const selected = backup.value;
      backup.replaceChildren(new Option("Select a local backup", ""));
      for (const [index, file] of result.backups.entries()) {
        backup.add(
          new Option(`Backup ${index + 1} · ${file.slice(9, 17)}`, file),
        );
      }
      if (result.backups.includes(selected)) backup.value = selected;
      if (result.archiveRecovery) {
        backup.disabled = confirm.disabled = result.backups.length === 0;
        if (
          result.archiveRecovery === "required" &&
          result.backups.length === 0
        )
          status.textContent =
            "Archive unavailable. No saved backup is available to select.";
      }
    } catch {
      status.textContent = "The local archive is unavailable.";
    } finally {
      loading = false;
      if (!panel.hidden) timer = window.setTimeout(() => void load(), 2_000);
    }
  }

  return () => {
    void load();
    if (archiveRecovery) return;
    void migration.refresh();
    void request<PreferenceTransfer>("/api/legacy-preferences")
      .then((state) => {
        preferences.hidden = state.available !== true;
      })
      .catch(() => {
        preferences.hidden = true;
      });
    void request<CacheTransfer>("/api/legacy-caches")
      .then((state) => {
        caches.hidden = state.available !== true;
      })
      .catch(() => {
        caches.hidden = true;
      });
    void request<SeenTransfer>("/api/legacy-viewing")
      .then(showViewing)
      .catch(() => {
        viewing.hidden = true;
      });
  };
}
