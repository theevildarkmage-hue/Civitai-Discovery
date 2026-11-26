export const pages = [
  { id: "overview", title: "Workspace" },
  { id: "apps", title: "App Manager" },
  { id: "settings", title: "Settings" },
  { id: "data", title: "Storage" },
  { id: "diagnostics", title: "Diagnostics" },
] as const;

export type PageId = (typeof pages)[number]["id"];

export function isPageId(value: string): value is PageId {
  return pages.some((page) => page.id === value);
}

export function buildNavigation(
  nav: HTMLElement,
  onSelect: (id: PageId) => void,
  layout: "tabs" | "stack",
): (active: PageId) => void {
  nav.className =
    layout === "stack" ? "navigation navigation-stack" : "navigation";
  const controls = pages.map(({ id, title }) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = title;
    button.addEventListener("click", () => onSelect(id));
    nav.append(button);
    return { id, button };
  });
  nav.hidden = false;
  return (active) => {
    for (const { id, button } of controls) {
      if (id === active) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
  };
}
