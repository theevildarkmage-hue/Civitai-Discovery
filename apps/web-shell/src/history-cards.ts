import {
  ArtworkDeck,
  renderArtworkCard,
  watchArtworkCovers,
} from "../../../packages/sdk/src/artwork-card";
import {
  labelSeen,
  watchSeen,
} from "../../../packages/sdk/src/viewing-observer";
import {
  decorateCardPage,
  originalCover,
  readCardDecorations,
} from "./card-decorations";

export type HistoryCard = {
  id: number;
  creator: string;
  media_type: "image" | "video";
  hasMedia: boolean;
  createdDay?: string | null;
  complete: boolean;
  seenArtwork?: boolean;
  knownCount?: number;
  seenCount?: number;
  historyPosition?: number;
};

type Rendered = ReturnType<typeof renderArtworkCard>;
type Options = Parameters<typeof renderArtworkCard>[1];
type Read = <T>(path: string) => Promise<T>;

function workLabel(card: HistoryCard) {
  if (card.historyPosition !== undefined)
    return `#${card.historyPosition.toLocaleString()} in this history`;
  return card.knownCount === undefined
    ? ""
    : `${(card.seenCount ?? 0).toLocaleString()} of ${card.knownCount.toLocaleString()}${card.complete ? "" : " so far"} seen`;
}

export function mountHistoryCards(
  section: HTMLElement,
  container: HTMLElement,
  app: string,
  sourceOptions: (card: HistoryCard) => Options,
  onSeen: (ids: number[], leaving: boolean) => Promise<readonly number[]>,
  onRemove: (reason: "missing" | "filtered", artwork: number) => void,
  readDecorations?: Read,
) {
  const list = document.createElement("div");
  list.className = "sdk-artwork-grid";
  container.replaceChildren(list);
  const deck = new ArtworkDeck(
    section,
    document.getElementById("navigation") ?? undefined,
  );
  const sources = new Map<HTMLElement, string>();
  const covers = watchArtworkCovers(section, sources, originalCover);
  const seen = watchSeen(new Map(), onSeen);
  const entries = new Map<number, { card: HistoryCard; rendered: Rendered }>();
  let live = true;

  function forget(id: number): boolean {
    const entry = entries.get(id);
    if (!entry) return false;
    seen.forget(entry.rendered.trigger);
    const focus = entry.rendered.element.contains(document.activeElement);
    entry.rendered.dispose();
    entries.delete(id);
    return focus;
  }

  return {
    paint(cards: readonly HistoryCard[], focusFallback: HTMLElement) {
      if (!live) return;
      const visible = new Map(cards.map((card) => [card.id, card]));
      let lostFocus = false;
      for (const [id, { card }] of entries) {
        const next = visible.get(id);
        if (
          !next ||
          next.creator !== card.creator ||
          next.createdDay !== card.createdDay ||
          next.hasMedia !== card.hasMedia ||
          next.media_type !== card.media_type
        )
          lostFocus = forget(id) || lostFocus;
      }
      const added = new Map<number, Rendered>();
      for (const [at, card] of cards.entries()) {
        let rendered = entries.get(card.id)?.rendered;
        if (!rendered) {
          rendered = renderArtworkCard(
            { ...card, works: 1 },
            {
              ...sourceOptions(card),
              subtitle: workLabel(card),
              removed: (_work, reason) => {
                forget(card.id);
                if (live) onRemove(reason, card.id);
              },
            },
            deck,
            sources,
          );
          seen.observe(rendered.trigger, card.id);
          added.set(card.id, rendered);
        } else {
          rendered.setSubtitle(workLabel(card));
          if (card.seenArtwork) labelSeen(rendered.trigger, true);
        }
        entries.set(card.id, { card, rendered });
        if (list.children[at] !== rendered.element)
          list.insertBefore(rendered.element, list.children[at] ?? null);
      }
      list.hidden = !cards.length;
      if (lostFocus) focusFallback.focus();
      covers.add(sources);
      if (readDecorations && added.size) {
        const scope = new URLSearchParams({ app_id: app, history: "true" });
        void readCardDecorations(readDecorations, scope, added.keys())
          .then((values) => {
            if (live && section.isConnected)
              covers.add(decorateCardPage(scope, added, values));
          })
          .catch(() => undefined);
      }
    },
    dispose() {
      live = false;
      seen(true);
      covers();
      Array.from(entries.keys()).forEach(forget);
      deck.dispose();
      list.remove();
    },
  };
}
