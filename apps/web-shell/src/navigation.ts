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
  const controls = pages.map(({ id, title }) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = title;
    if (id === "apps") {
      button.className = "add-app";
      button.textContent = "+ Add App";
      button.setAttribute("aria-label", "Add App — App Manager");
    }
    button.addEventListener("click", () => onSelect(id));
    nav.append(button);
    return { id, button };
  });
  nav.hidden = false;
  let selected: PageId = "overview";
  let activeApp: string | undefined;
  const installed = new Map<string, HTMLButtonElement>();
  function select(active: PageId, app?: string): void {
    selected = active;
    activeApp = app;
    for (const { id, button } of controls) {
      if (id === active && !app) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    for (const [id, button] of installed) {
      if (id === app) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
  }
  function apps(rows: AppTab[]): void {
    const anchor = controls.find(({ id }) => id === "settings")?.button ?? null;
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
      nav.insertBefore(button, anchor);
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
