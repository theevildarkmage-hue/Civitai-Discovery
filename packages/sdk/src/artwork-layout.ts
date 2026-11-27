/** Reserve only geometry while policy changes retire the old artwork DOM. */
export function holdArtworkLayout(root: HTMLElement): () => void {
  const height = root.getBoundingClientRect().height;
  if (height <= 0) return () => undefined;
  const viewport = root.ownerDocument.documentElement;
  const previous = root.style.minBlockSize;
  const documentMinimum = viewport.style.minBlockSize;
  const anchoring = viewport.style.overflowAnchor;
  viewport.style.minBlockSize = `${viewport.scrollHeight}px`;
  viewport.style.overflowAnchor = "none";
  root.style.minBlockSize = `${height}px`;
  return () => {
    root.style.minBlockSize = previous;
    viewport.style.minBlockSize = documentMinimum;
    viewport.style.overflowAnchor = anchoring;
  };
}
