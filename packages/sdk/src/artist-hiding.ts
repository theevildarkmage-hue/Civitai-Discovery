import { openArtworkActionDialog } from "./artwork-detail";

export function showHideArtist(
  host: HTMLElement,
  trigger: HTMLElement,
  creator: string,
  hide: () => Promise<{ hidden: boolean }>,
  changed: () => void,
): void {
  const { dialog, frame, close } = openArtworkActionDialog(
    host,
    "Hide this artist",
    trigger,
  );
  const note = document.createElement("p");
  note.textContent = `Hide all content from ${creator} on Civitai? You can undo this in Civitai Content Controls.`;
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  const confirm = document.createElement("button");
  confirm.type = "button";
  confirm.textContent = "Hide artist on Civitai";
  close.textContent = "Cancel";
  frame.append(note, confirm, status);
  confirm.addEventListener("click", () => {
    if (!dialog.open || confirm.disabled) return;
    confirm.disabled = true;
    close.textContent = "Close";
    status.textContent = "Waiting for confirmation from Civitai…";
    const notConfirmed =
      "Could not confirm the hide. Check your Civitai Content Controls.";
    void hide()
      .then((result) => {
        if (!result.hidden) {
          if (dialog.open) status.textContent = notConfirmed;
          return;
        }
        if (dialog.open) dialog.close();
        changed();
      })
      .catch((error: unknown) => {
        if (dialog.open)
          status.textContent =
            error instanceof Error ? error.message : notConfirmed;
      });
  });
}
