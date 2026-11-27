import type { PlaybackStatus } from "./video-playback";
import "./video-feedback.css";

export function createVideoFeedback(
  host: HTMLElement,
  kind: "card" | "detail",
  activate: (status: PlaybackStatus) => void,
) {
  const wrapper = document.createElement("div");
  wrapper.className = `sdk-video-feedback sdk-video-feedback-${kind}`;
  wrapper.hidden = true;
  const message = document.createElement("span");
  message.setAttribute("role", "status");
  const action = document.createElement("button");
  action.type = "button";
  action.hidden = true;
  let current: PlaybackStatus | undefined;
  action.addEventListener("click", (event) => {
    event.stopPropagation();
    if (current?.action) activate(current);
  });
  wrapper.append(message, action);
  host.append(wrapper);
  return {
    update(next: PlaybackStatus) {
      current = next;
      if (message.textContent !== next.message)
        message.textContent = next.message;
      action.hidden = !next.action;
      action.textContent = next.action ?? "";
      wrapper.hidden = !next.message;
    },
    dispose() {
      wrapper.remove();
    },
  };
}
