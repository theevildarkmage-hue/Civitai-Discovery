export const pages = [
  { id: "apps", title: "App Manager" },
  { id: "overview", title: "Workspace" },
  { id: "settings", title: "Settings" },
  { id: "data", title: "Storage" },
  { id: "diagnostics", title: "Diagnostics" },
] as const;

export type PageId = (typeof pages)[number]["id"];
export type AppTab = { id: string; name: string };

export function isPageId(value: string): value is PageId {
  return pages.some((page) => page.id === value);
}

export function startupDestination(
  page: string,
  app: string,
  registry?: {
    safeMode: boolean;
    communityReady?: boolean;
    optional: readonly { id: string; enabled: boolean }[];
  },
): { page: PageId; app?: string } {
  const saved = isPageId(page) ? page : undefined;
  if (registry?.safeMode)
    return {
      page:
        saved && saved !== "overview" && !(saved === "apps" && app)
          ? saved
          : "diagnostics",
    };
  const enabled = (id: string) =>
    registry?.optional.some((row) => row.id === id && row.enabled) === true;
  const community = enabled("community") && registry?.communityReady === true;
  if (saved && saved !== "apps") return { page: saved };
  if (saved === "apps" && !app) return { page: saved };
  if (saved === "apps" && enabled(app) && (app !== "community" || community))
    return { page: "apps", app };
  if (community) return { page: "apps", app: "community" };
  if (
    enabled("daily-gallery") &&
    (enabled("community") || (saved === "apps" && app === "community"))
  )
    return { page: "apps", app: "daily-gallery" };
  return { page: saved === "apps" ? "apps" : "overview" };
}

export function buildNavigation(
  nav: HTMLElement,
  onSelect: (id: PageId) => void,
  layout: "tabs" | "stack",
  onApp: (id: string) => void,
): {
  select: (active: PageId, app?: string) => void;
  apps: (rows: AppTab[]) => void;
} {
  nav.className =
    layout === "stack" ? "navigation navigation-stack" : "navigation";
  const launcher = document.createElement("button");
  launcher.type = "button";
  launcher.className = "app-launcher";
  launcher.title = "App Manager";
  launcher.setAttribute("aria-label", "App Manager");
  const icon = document.createElement("span");
  icon.className = "app-launcher-icon";
  icon.setAttribute("aria-hidden", "true");
  for (let tile = 0; tile < 4; tile++)
    icon.append(document.createElement("span"));
  launcher.append(icon);
  launcher.addEventListener("click", () => onSelect("apps"));
  nav.append(launcher);
  nav.hidden = false;
  let selected: PageId = "overview";
  let activeApp: string | undefined;
  const installed = new Map<string, HTMLButtonElement>();
  function select(active: PageId, app?: string): void {
    selected = active;
    activeApp = app;
    if (active === "apps" && !app)
      launcher.setAttribute("aria-current", "page");
    else launcher.removeAttribute("aria-current");
    for (const [id, button] of installed) {
      if (id === app) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
  }
  function apps(rows: AppTab[]): void {
    rows = rows.filter(({ id }) => id !== "field-notes");
    const previous = document.activeElement;
    for (const [id, button] of installed) {
      if (!rows.some((row) => row.id === id)) {
        button.remove();
        installed.delete(id);
      }
    }
    const order = ["daily-gallery", "time-machine", "my-profile", "community"];
    const position = (id: string) => {
      const index = order.indexOf(id);
      return index < 0 ? order.length : index;
    };
    for (const row of [...rows].sort(
      (a, b) => position(a.id) - position(b.id),
    )) {
      let button = installed.get(row.id);
      if (!button) {
        button = document.createElement("button");
        button.className = "app-tab";
        button.type = "button";
        button.addEventListener("click", () => onApp(row.id));
        installed.set(row.id, button);
      }
      button.textContent = row.name;
      nav.append(button);
    }
    if (
      previous instanceof HTMLButtonElement &&
      nav.contains(previous) &&
      document.activeElement !== previous
    )
      previous.focus();
    select(selected, activeApp);
  }
  return { select, apps };
}
