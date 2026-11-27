import { openArtworkDialog } from "./artwork-detail";
import "./artwork-collections.css";

export type CollectionActions = {
  list: () => Promise<{
    collections: { id: number; name: string }[];
    canSave: boolean;
  }>;
  save: (id: number) => Promise<{ collectionName: string; added: boolean }>;
};

export function showArtworkCollections(
  host: HTMLElement,
  trigger: HTMLElement,
  actions: CollectionActions,
): void {
  const { dialog, frame } = openArtworkDialog(
    host,
    "Add image to collection",
    trigger,
  );
  dialog.classList.add("sdk-collection-dialog");
  const header = document.createElement("div");
  header.className = "sdk-collection-header";
  header.append(...frame.children);
  frame.append(header);
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  status.textContent = "Loading Civitai collections…";
  const choices = document.createElement("div");
  choices.className = "actions";
  frame.append(status, choices);
  const current = () => dialog.open && dialog.isConnected;

  function failure(error: unknown, fallback: string): void {
    if (!current()) return;
    status.textContent = error instanceof Error ? error.message : fallback;
  }

  void actions
    .list()
    .then(({ collections, canSave }) => {
      if (!current()) return;
      status.textContent = !collections.length
        ? "No image collections available."
        : canSave
          ? "Choose a collection on Civitai."
          : "Sign out and back in to allow collection changes.";
      for (const collection of collections) {
        const choice = document.createElement("button");
        choice.type = "button";
        choice.textContent = collection.name;
        choice.disabled = !canSave;
        choice.addEventListener("click", () => {
          if (!current() || choice.disabled) return;
          for (const button of choices.querySelectorAll("button"))
            button.disabled = true;
          status.textContent = "Saving to Civitai…";
          void actions
            .save(collection.id)
            .then((result) => {
              if (!current()) return;
              status.textContent = result.added
                ? `Added to ${result.collectionName}.`
                : "Could not confirm the save. Check the collection on Civitai.";
              choices.replaceChildren();
            })
            .catch((error: unknown) => {
              if (!current()) return;
              failure(
                error,
                "Could not confirm the save. Check the collection on Civitai.",
              );
              choices.replaceChildren();
            });
        });
        choices.append(choice);
      }
    })
    .catch((error: unknown) =>
      failure(error, "Civitai collections could not be read."),
    );
}
