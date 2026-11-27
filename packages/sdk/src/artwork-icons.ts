const ns = "http://www.w3.org/2000/svg";

export function artworkChevron(direction: "left" | "right"): SVGSVGElement {
  const icon = document.createElementNS(ns, "svg");
  icon.setAttribute("aria-hidden", "true");
  icon.setAttribute("focusable", "false");
  icon.setAttribute("viewBox", "0 0 24 24");
  icon.classList.add("sdk-artwork-chevron");
  const line = document.createElementNS(ns, "path");
  line.setAttribute(
    "d",
    direction === "left" ? "M 15 6 L 9 12 L 15 18" : "M 9 6 L 15 12 L 9 18",
  );
  line.setAttribute("fill", "none");
  line.setAttribute("stroke", "currentColor");
  line.setAttribute("stroke-width", "2.6");
  line.setAttribute("stroke-linecap", "round");
  line.setAttribute("stroke-linejoin", "round");
  icon.append(line);
  return icon;
}
