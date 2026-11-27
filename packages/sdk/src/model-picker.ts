export const MAX_SELECTED_MODELS = 20;

/** Native multi-select and its search over the current authorized model labels. */
export function modelPicker(onChange: () => void) {
  const root = document.createElement("div");
  root.className = "gallery-model-picker";
  const find = document.createElement("input");
  find.type = "search";
  find.maxLength = 120;
  const findLabel = document.createElement("label");
  findLabel.textContent = "Find a model";
  findLabel.append(find);
  const label = document.createElement("label");
  label.textContent = "Generation model";
  const choice = document.createElement("select");
  choice.setAttribute("aria-label", "Generation model");
  choice.multiple = true;
  choice.size = 4;
  choice.className = "gallery-model-choice";
  choice.title = "Choose one or more generation models";
  label.append(choice);
  const clear = document.createElement("button");
  clear.type = "button";
  clear.textContent = "Clear model selection";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  root.append(findLabel, label, clear, status);
  let selected: string[] = [];

  function paintCurrent() {
    for (const option of choice.options) {
      option.selected = option.value
        ? selected.includes(option.value)
        : !selected.length;
    }
    clear.disabled = !selected.length;
  }

  function search() {
    const typed = find.value.trim().toLocaleLowerCase();
    let matches = 0;
    for (const option of choice.options) {
      if (!option.value) continue;
      const match = !typed || option.value.toLocaleLowerCase().includes(typed);
      if (match) matches++;
      option.hidden = !match && !selected.includes(option.value);
    }
    status.textContent =
      typed && !matches ? "No model labels match this search." : "";
  }

  function changed() {
    const next = Array.from(
      choice.selectedOptions,
      (entry) => entry.value,
    ).filter(Boolean);
    if (next.length > MAX_SELECTED_MODELS) {
      paintCurrent();
      status.textContent = `Choose at most ${MAX_SELECTED_MODELS} models. Your selection is unchanged.`;
      return;
    }
    selected = next;
    paintCurrent();
    search();
    onChange();
  }

  find.addEventListener("input", search);
  find.addEventListener("keydown", (event) => {
    if (event.key === "Enter") event.preventDefault();
  });
  choice.addEventListener("change", changed);
  clear.addEventListener("click", () => {
    selected = [];
    find.value = "";
    paintCurrent();
    search();
    onChange();
  });
  return {
    root,
    selection: () => [...selected],
    update(
      active: string[],
      labels: string[],
      counts?: ReadonlyMap<string, number>,
    ) {
      selected = [...active];
      choice.replaceChildren(new Option("All models", ""));
      for (const name of new Set([...labels, ...active])) {
        const count = counts?.get(name);
        choice.append(
          new Option(
            count === undefined ? name : `${name} · ${count.toLocaleString()}`,
            name,
          ),
        );
      }
      root.hidden = !labels.length && !active.length;
      paintCurrent();
      search();
    },
  };
}
