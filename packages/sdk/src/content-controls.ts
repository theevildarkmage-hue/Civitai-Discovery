export type MediaSelection = "all" | "image" | "video";

export function mediaSelection(value?: string | null): MediaSelection {
  return value === "image" || value === "video" ? value : "all";
}

export function mediaFilter(labelText: string, value: MediaSelection = "all") {
  const label = document.createElement("label");
  label.textContent = labelText;
  const select = document.createElement("select");
  for (const [key, title] of [
    ["all", "All media"],
    ["image", "Images"],
    ["video", "Videos"],
  ] as const) {
    const option = document.createElement("option");
    option.value = key;
    option.textContent = title;
    select.append(option);
  }
  select.value = value;
  label.append(select);
  return { label, select, value: () => mediaSelection(select.value) };
}
