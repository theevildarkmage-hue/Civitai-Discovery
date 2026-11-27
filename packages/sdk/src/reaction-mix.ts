import "./reaction-mix.css";

export type ReactionMixEntry = {
  reaction: string;
  count: number;
  percent: number;
};

const palette = {
  Like: "#3987e5",
  Heart: "#d95926",
  Laugh: "#199e70",
  Cry: "#c98500",
  Dislike: "#9085e9",
} as const;

function tint(name: string) {
  return Object.hasOwn(palette, name)
    ? palette[name as keyof typeof palette]
    : "currentColor";
}

function vector(element: "svg" | "circle" | "g") {
  return document.createElementNS("http://www.w3.org/2000/svg", element);
}

function ring(stroke: string) {
  const circle = vector("circle");
  circle.setAttribute("cx", "50");
  circle.setAttribute("cy", "50");
  circle.setAttribute("r", "38");
  circle.setAttribute("fill", "none");
  circle.setAttribute("stroke", stroke);
  circle.setAttribute("stroke-width", "12");
  return circle;
}

/** The legend carries exact values even when a very small slice becomes a hairline. */
export function reactionMix(entries: readonly ReactionMixEntry[]): HTMLElement {
  const result = document.createElement("div");
  result.className = "reaction-mix";
  const total = entries.reduce((sum, entry) => sum + entry.count, 0);
  const drawn = entries.filter((entry) => entry.count > 0);
  const wrap = document.createElement("div");
  wrap.className = "reaction-mix-ring";
  const chart = vector("svg");
  chart.setAttribute("viewBox", "0 0 100 100");
  chart.setAttribute("aria-hidden", "true");
  const slices = vector("g");
  slices.setAttribute("transform", "rotate(-90 50 50)");
  const track = ring("currentColor");
  track.classList.add("reaction-mix-track");
  slices.append(track);
  const circumference = 2 * Math.PI * 38;
  let used = 0;
  for (const entry of drawn) {
    const span = (entry.count / total) * circumference;
    const length = drawn.length === 1 ? circumference : Math.max(span - 2, 1);
    const segment = ring(tint(entry.reaction));
    segment.setAttribute(
      "stroke-dasharray",
      `${length} ${circumference - length}`,
    );
    segment.setAttribute("stroke-dashoffset", String(-used));
    slices.append(segment);
    used += span;
  }
  chart.append(slices);
  const center = document.createElement("div");
  const number = document.createElement("strong");
  number.textContent = total.toLocaleString();
  const noun = document.createElement("span");
  noun.textContent = total === 1 ? "reaction" : "reactions";
  center.append(number, noun);
  wrap.append(chart, center);

  const legend = document.createElement("ul");
  for (const entry of entries) {
    const row = document.createElement("li");
    const sample = vector("svg");
    sample.setAttribute("viewBox", "0 0 100 100");
    sample.setAttribute("aria-hidden", "true");
    const circle = ring(tint(entry.reaction));
    circle.setAttribute("fill", tint(entry.reaction));
    sample.append(circle);
    row.append(
      sample,
      `${entry.reaction} · ${entry.count.toLocaleString()} · ${entry.percent.toLocaleString()}%`,
    );
    legend.append(row);
  }
  if (!entries.length) {
    const empty = document.createElement("li");
    empty.textContent = "There are no reactions in the saved activity.";
    legend.append(empty);
  }
  result.append(wrap, legend);
  return result;
}
