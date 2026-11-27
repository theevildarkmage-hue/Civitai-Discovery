import "./suggestion-list.css";

export type Suggestion<T> = { value: T; label: string; description?: string };

let nextListId = 0;

export function mountSuggestionList<T>(
  input: HTMLInputElement,
  list: HTMLElement,
  status: HTMLElement,
  lookup: (query: string, signal: AbortSignal) => Promise<Suggestion<T>[]>,
  select: (value: T) => void,
  messages: { empty: string; failure: string },
) {
  list.id = `sdk-suggestions-${++nextListId}`;
  list.dataset.sdkComponent = "suggestion-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);
  input.setAttribute("aria-expanded", "false");
  input.autocomplete = "off";
  status.setAttribute("role", "status");
  const listeners = new AbortController();
  const { signal } = listeners;
  let pending: AbortController | undefined;
  let timer: number | undefined;
  let options: Suggestion<T>[] = [];
  let active = -1;

  function reset() {
    pending?.abort();
    pending = undefined;
    window.clearTimeout(timer);
    timer = undefined;
    options = [];
    active = -1;
    list.replaceChildren();
    list.hidden = true;
    status.textContent = "";
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }

  function choose(index: number) {
    const option = options[index];
    if (!option) return;
    reset();
    input.value = "";
    select(option.value);
  }

  function queue() {
    reset();
    const query = input.value.trim();
    if (!query) return;
    timer = window.setTimeout(async () => {
      timer = undefined;
      const read = new AbortController();
      pending = read;
      try {
        const matches = await lookup(query, read.signal);
        if (read.signal.aborted || document.activeElement !== input) return;
        options = matches;
        if (!matches.length) status.textContent = messages.empty;
        for (const [index, option] of matches.entries()) {
          const item = document.createElement("div");
          item.id = `${list.id}-${index}`;
          item.setAttribute("role", "option");
          item.setAttribute("aria-selected", "false");
          const name = document.createElement("span");
          name.textContent = option.label;
          item.append(name);
          if (option.description) {
            const description = document.createElement("small");
            description.textContent = option.description;
            item.append(description);
          }
          item.addEventListener("mousedown", (event) => event.preventDefault());
          item.addEventListener("click", () => choose(index));
          list.append(item);
        }
        list.hidden = matches.length === 0;
        input.setAttribute("aria-expanded", String(matches.length > 0));
      } catch {
        if (!read.signal.aborted && document.activeElement === input)
          status.textContent = messages.failure;
      } finally {
        if (pending === read) pending = undefined;
      }
    }, 120);
  }

  input.addEventListener("input", queue, { signal });
  input.addEventListener("focus", queue, { signal });
  input.addEventListener("blur", reset, { signal });
  input.addEventListener(
    "keydown",
    (event) => {
      if (event.isComposing) return;
      if (event.key === "Escape" && (options.length || pending || timer)) {
        event.preventDefault();
        event.stopPropagation();
        reset();
        return;
      }
      if (!options.length || event.altKey || event.ctrlKey || event.metaKey)
        return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        active =
          active < 0
            ? event.key === "ArrowDown"
              ? 0
              : options.length - 1
            : (active + (event.key === "ArrowDown" ? 1 : -1) + options.length) %
              options.length;
        for (const [index, row] of Array.from(list.children).entries())
          row.setAttribute("aria-selected", String(index === active));
        const item = list.children[active];
        if (!item) return;
        input.setAttribute("aria-activedescendant", item.id);
        item.scrollIntoView({ block: "nearest" });
      } else if (event.key === "Enter") {
        event.preventDefault();
        choose(Math.max(active, 0));
      }
    },
    { signal },
  );
  return {
    reset,
    dispose() {
      listeners.abort();
      reset();
    },
  };
}
