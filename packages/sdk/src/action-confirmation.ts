import "./action-confirmation.css";

export function confirmAction(
  host: HTMLElement,
  trigger: HTMLElement,
  options: {
    title: string;
    description: string;
    confirm: string;
    pending: string;
    failure: string;
    apply: () => Promise<void>;
    fallback?: () => HTMLElement | null;
  },
): void {
  const dialog = document.createElement("dialog");
  dialog.className = "sdk-action-confirmation";
  dialog.setAttribute("aria-label", options.title);
  const title = document.createElement("h3");
  title.textContent = options.title;
  const description = document.createElement("p");
  description.textContent = options.description;
  const choices = document.createElement("div");
  choices.className = "actions";
  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.textContent = "Cancel";
  const confirm = document.createElement("button");
  confirm.type = "button";
  confirm.textContent = options.confirm;
  confirm.className = "sdk-confirm-destructive";
  const status = document.createElement("p");
  status.setAttribute("role", "status");
  choices.append(cancel, confirm);
  dialog.append(title, description, choices, status);
  host.append(dialog);

  cancel.addEventListener("click", () => dialog.close());
  dialog.addEventListener("cancel", (event) => {
    if (confirm.disabled) event.preventDefault();
  });
  dialog.addEventListener(
    "close",
    () => {
      dialog.remove();
      const focus =
        trigger.isConnected &&
        !trigger.closest("[hidden]") &&
        !trigger.matches(":disabled")
          ? trigger
          : options.fallback?.();
      focus?.focus({ preventScroll: true });
    },
    { once: true },
  );
  confirm.addEventListener("click", async () => {
    if (!dialog.open || confirm.disabled) return;
    confirm.disabled = cancel.disabled = true;
    status.textContent = options.pending;
    try {
      await options.apply();
      if (dialog.open) dialog.close();
    } catch {
      if (!dialog.open || !dialog.isConnected) return;
      status.textContent = options.failure;
      confirm.disabled = cancel.disabled = false;
      cancel.focus();
    }
  });
  dialog.showModal();
  cancel.focus();
}
