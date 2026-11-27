export type ArtworkAttribution = { name: string; timestamp?: string };

const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium" });

export function renderArtworkAttribution(
  target: HTMLElement,
  credit?: ArtworkAttribution,
): void {
  target.replaceChildren();
  target.hidden = !credit;
  if (!credit) return;
  const name = credit.name;
  const date = credit.timestamp && new Date(credit.timestamp);
  const stamp =
    date && Number.isFinite(date.getTime()) ? dateFormat.format(date) : "";
  target.append("Recommended by ");
  try {
    if (!name || name.length > 200 || /^\.{1,2}$/.test(name))
      throw new Error("Invalid attribution");
    const link = document.createElement("a");
    link.href = "https://civitai.com/user/" + encodeURIComponent(name);
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.textContent = name;
    target.append(link);
  } catch {
    target.append(name);
  }
  if (stamp) target.append(" · " + stamp);
}
