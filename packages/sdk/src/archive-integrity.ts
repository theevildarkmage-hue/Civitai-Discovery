import { confirmAction } from "./action-confirmation";
import { chicagoToday, type ArchiveSegment } from "./archive-calendar";

type IntegrityPeriod = ArchiveSegment;
export type IntegrityRange = { day: string; segment: IntegrityPeriod };
export type IntegrityReport = IntegrityRange & {
  feeds: {
    period: Exclude<IntegrityPeriod, "all">;
    rating: number;
    wrongBounds: boolean;
    invalidMemberships: number;
    missingMemberships: number;
  }[];
  repaired: boolean;
};

function element<K extends keyof HTMLElementTagNameMap>(tag: K, text = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  return node;
}

export function archiveIntegrity(transport: {
  review: (
    scope: IntegrityRange,
    signal: AbortSignal,
  ) => Promise<IntegrityReport>;
  apply: (scope: IntegrityRange) => Promise<IntegrityReport>;
  changed: () => void;
}) {
  const panel = element("section");
  panel.className = "storage-section";
  panel.setAttribute("aria-label", "Archive integrity");
  const form = element("form");
  const dateLabel = element("label", "Archive check date");
  const date = element("input");
  date.type = "date";
  date.required = true;
  date.min = "2000-01-01";
  date.max = chicagoToday();
  dateLabel.append(date);
  const periodLabel = element("label", "Archive check period");
  const period = element("select");
  for (const [value, label] of [
    ["all", "Full day"],
    ["morning", "Morning"],
    ["evening", "Evening"],
  ]) {
    period.add(new Option(label, value));
  }
  periodLabel.append(period);
  const fields = element("div");
  fields.className = "fields";
  fields.append(dateLabel, periodLabel);
  const review = element("button", "Check selected archive");
  review.type = "submit";
  const fix = element("button", "Repair saved memberships");
  fix.type = "button";
  fix.hidden = true;
  const actions = element("div");
  actions.className = "actions";
  actions.append(review, fix);
  form.append(fields, actions);
  const result = element("p");
  result.setAttribute("role", "status");
  const details = element("ul");
  details.hidden = true;
  panel.append(
    element("h3", "Archive integrity"),
    element(
      "p",
      "Check saved coverage and artwork memberships without contacting Civitai. Repair never deletes artwork.",
    ),
    form,
    result,
    details,
  );

  const labels = new Map([
    [1, "PG"],
    [2, "PG-13"],
    [4, "R"],
    [8, "X"],
    [16, "XXX"],
  ]);
  let last: IntegrityReport | undefined;
  let current: AbortController | undefined;
  let applying = false;
  function clear() {
    last = undefined;
    current?.abort();
    current = undefined;
    fix.hidden = details.hidden = true;
    details.replaceChildren();
    result.textContent = "";
  }
  function show(report: IntegrityReport) {
    last = report;
    const issues = report.feeds.filter(
      ({ wrongBounds, invalidMemberships, missingMemberships }) =>
        wrongBounds || invalidMemberships > 0 || missingMemberships > 0,
    );
    fix.hidden = issues.length === 0 || report.repaired;
    details.hidden = issues.length === 0;
    details.replaceChildren();
    if (!report.feeds.length)
      result.textContent = "No saved coverage for this period.";
    else if (report.repaired)
      result.textContent =
        "Archive memberships repaired. No artwork was deleted.";
    else if (!issues.length)
      result.textContent =
        "Saved memberships and period boundaries match. This check does not verify provider coverage.";
    else
      result.textContent =
        "Archive discrepancies found. No records have been changed.";
    for (const issue of issues) {
      const title = issue.period === "morning" ? "Morning" : "Evening";
      const prefix = [title, labels.get(issue.rating)]
        .filter(Boolean)
        .join(" · ");
      details.append(
        element(
          "li",
          [
            `${prefix}.`,
            issue.wrongBounds
              ? report.repaired
                ? "Coverage reopened for verification."
                : "Receipt has incorrect Chicago boundaries."
              : "",
            issue.invalidMemberships
              ? `${issue.invalidMemberships.toLocaleString()} invalid ${issue.invalidMemberships === 1 ? "link" : "links"}${report.repaired ? " removed" : ""}.`
              : "",
            issue.missingMemberships
              ? `${issue.missingMemberships.toLocaleString()} ${issue.missingMemberships === 1 ? "link" : "links"} ${report.repaired ? "restored" : "missing"}.`
              : "",
          ]
            .filter(Boolean)
            .join(" "),
        ),
      );
    }
  }

  date.addEventListener("input", clear);
  period.addEventListener("change", clear);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (applying) return;
    clear();
    const request = new AbortController();
    current = request;
    const scope = { day: date.value, segment: period.value as IntegrityPeriod };
    result.textContent = "Checking saved membership and coverage.";
    try {
      const report = await transport.review(scope, request.signal);
      if (current === request) show(report);
    } catch (error) {
      if (current === request)
        result.textContent =
          error instanceof Error
            ? error.message
            : "The check could not be completed.";
    }
  });
  fix.addEventListener("click", () => {
    if (!last || applying) return;
    const { day, segment } = last;
    confirmAction(panel, fix, {
      title: "Repair the selected archive?",
      description:
        "Correct membership links for this period. Saved artwork stays available, and any incorrect coverage must be verified again.",
      confirm: "Confirm archive repair",
      pending: "Repairing saved memberships.",
      failure: "The archive was not repaired. Review the status and retry.",
      fallback: () => review,
      apply: async () => {
        applying = true;
        date.disabled = period.disabled = review.disabled = true;
        try {
          const report = await transport.apply({ day, segment });
          show(report);
          if (report.repaired) transport.changed();
        } catch (error) {
          result.textContent =
            error instanceof Error ? error.message : "Archive repair failed.";
          throw error;
        } finally {
          applying = false;
          date.disabled = period.disabled = review.disabled = false;
        }
      },
    });
  });
  return { panel };
}
