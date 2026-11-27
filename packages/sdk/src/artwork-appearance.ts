import "./artwork-appearance.css";

const sizes = ["small", "medium", "large"] as const;
type CardSize = (typeof sizes)[number];
const sizeKey = "discovery-artwork-card-size";
const normal: CardSize = "large";
// Until the host has loaded the saved preference, do not start unexpected audio.
let detailSound = false;

function validSize(value: string | null): value is CardSize {
  return sizes.some((size) => size === value);
}

function currentSize(): CardSize {
  const selected = document.documentElement.dataset.artworkSize ?? null;
  return validSize(selected) ? selected : normal;
}

function show(size: CardSize): void {
  if (size === normal) delete document.documentElement.dataset.artworkSize;
  else document.documentElement.dataset.artworkSize = size;
}

export function loadArtworkAppearance(): void {
  try {
    const value = localStorage.getItem(sizeKey);
    if (validSize(value)) show(value);
  } catch {
    // A private browser can still change the live layout without storage.
  }
}

export function configureDetailVideoSound(enabled: boolean): void {
  detailSound = enabled;
}

export function detailVideoMuted(): boolean {
  return !detailSound;
}

function cardSizePreference() {
  const control = document.createElement("label");
  control.className = "sdk-card-size";
  const label = document.createElement("span");
  label.textContent = "Card size";
  const slider = document.createElement("input");
  slider.type = "range";
  slider.min = "0";
  slider.max = "2";
  slider.step = "1";
  const text = document.createElement("span");
  text.className = "sdk-card-size-value";
  text.setAttribute("aria-hidden", "true");
  control.append(label, slider, text);

  function paint(value: CardSize): void {
    const name = value.charAt(0).toUpperCase() + value.slice(1);
    slider.valueAsNumber = sizes.indexOf(value);
    slider.setAttribute("aria-valuetext", name);
    text.textContent = name;
  }

  function change(value: CardSize): void {
    show(value);
    paint(value);
    try {
      if (value === normal) localStorage.removeItem(sizeKey);
      else localStorage.setItem(sizeKey, value);
    } catch {
      // The visual change still applies in this document.
    }
  }

  paint(currentSize());
  slider.addEventListener("input", () => {
    const selected = sizes[slider.valueAsNumber];
    if (selected) change(selected);
  });
  return { control, reset: () => change(normal) };
}

export function artworkAppearanceMenu(): HTMLDetailsElement {
  const menu = document.createElement("details");
  menu.className = "sdk-artwork-appearance";
  const trigger = document.createElement("summary");
  trigger.setAttribute("aria-label", "Gallery appearance");
  trigger.title = "Gallery appearance";
  const icon = document.createElement("span");
  icon.textContent = "⚙";
  icon.setAttribute("aria-hidden", "true");
  trigger.append(icon);
  const panel = document.createElement("section");
  panel.setAttribute("aria-label", "Gallery appearance settings");
  const size = cardSizePreference();
  const reset = document.createElement("button");
  reset.type = "button";
  reset.textContent = "Reset card size";
  reset.addEventListener("click", size.reset);
  panel.append(size.control, reset);
  menu.append(trigger, panel);
  menu.addEventListener("focusout", (event) => {
    if (
      event.relatedTarget instanceof Node &&
      !menu.contains(event.relatedTarget)
    )
      menu.open = false;
  });
  menu.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !menu.open) return;
    menu.open = false;
    trigger.focus();
    event.stopPropagation();
  });
  return menu;
}
