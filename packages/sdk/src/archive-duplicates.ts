import {
  calendarDay,
  latestChicagoDay,
  type ArchiveSegment,
} from "./archive-calendar";
import "./archive-duplicates.css";

export type DuplicateReport = {
  scope: string;
  imageCount: number;
  hashedImages: number;
  hashCoveragePercent: number;
  duplicateGroups: number;
  duplicateUploads: number;
  crossCreatorGroups: number;
  crossDayGroups: number;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

const readableDate = new Intl.DateTimeFormat(undefined, {
  dateStyle: "long",
  timeZone: "UTC",
});

export function archiveDuplicates(
  read: (
    day: string,
    segment: ArchiveSegment,
    signal: AbortSignal,
  ) => Promise<DuplicateReport>,
) {
  const panel = element("section");
  panel.className = "storage-section sdk-archive-duplicates";
  panel.setAttribute("aria-label", "Duplicate artwork signals");
  panel.append(
    element("h3", "Duplicate artwork signals"),
    element(
      "p",
      "Compare saved hashes without downloading or deleting artwork. A matching hash and dimensions are a signal, not proof. Leave the date blank to check the whole archive.",
    ),
  );
  const form = element("form");
  const fields = element("div");
  fields.className = "fields";
  const dateLabel = element("label", "Report date (optional)");
  const day = element("input");
  day.type = "date";
  day.min = "2000-01-01";
  day.max = latestChicagoDay();
  dateLabel.append(day);
  const partLabel = element("label", "Duplicate report period");
  const part = element("select");
  part.append(
    new Option("Full day", "all"),
    new Option("Morning", "morning"),
    new Option("Evening", "evening"),
  );
  part.disabled = true;
  partLabel.append(part);
  fields.append(dateLabel, partLabel);
  const actions = element("div");
  actions.className = "actions";
  const button = element("button", "Check saved hashes");
  button.type = "submit";
  actions.append(button);
  form.append(fields, actions);
  const message = element("p");
  message.setAttribute("role", "status");
  const report = element("dl");
  report.className = "duplicate-metrics";
  report.hidden = true;
  panel.append(form, message, report);
  let current: AbortController | undefined;

  function invalidate() {
    current?.abort();
    current = undefined;
    button.disabled = false;
    report.hidden = true;
    report.replaceChildren();
    message.textContent = "";
  }

  day.addEventListener("input", () => {
    part.disabled = !day.value;
    if (!day.value) part.value = "all";
    invalidate();
  });
  day.addEventListener("focus", () => {
    day.max = latestChicagoDay();
  });
  part.addEventListener("change", invalidate);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    invalidate();
    const pending = new AbortController();
    current = pending;
    button.disabled = true;
    message.textContent = "Comparing saved archive hashes.";
    try {
      const result = await read(
        day.value,
        part.value as ArchiveSegment,
        pending.signal,
      );
      if (current !== pending || !panel.isConnected) return;
      const [reportDate, reportSegment] = result.scope.split("#");
      const parsed = calendarDay(reportDate);
      const formatted = parsed ? readableDate.format(parsed) : reportDate;
      const window =
        reportSegment === "morning"
          ? "Morning"
          : reportSegment === "evening"
            ? "Evening"
            : "";
      const target =
        result.scope === "all"
          ? "the whole archive"
          : [formatted, window].filter(Boolean).join(" · ");
      message.textContent = `Hash coverage for ${target} · ${result.hashedImages.toLocaleString()} of ${result.imageCount.toLocaleString()} eligible artworks (${result.hashCoveragePercent.toLocaleString()}%).`;
      for (const [label, count] of [
        ["Matching groups", result.duplicateGroups],
        ["Additional copies", result.duplicateUploads],
        ["Across different creators", result.crossCreatorGroups],
        ["Across different Chicago days", result.crossDayGroups],
      ] as const) {
        const item = element("div");
        item.append(
          element("dt", label),
          element("dd", count.toLocaleString()),
        );
        report.append(item);
      }
      report.hidden = false;
    } catch {
      if (current === pending)
        message.textContent =
          "The saved-hash report could not be read. Choose a date or try again.";
    } finally {
      if (current === pending) {
        current = undefined;
        button.disabled = false;
      }
    }
  });
  return { panel, invalidate };
}
