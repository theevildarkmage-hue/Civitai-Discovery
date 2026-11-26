"""Exact, conservative base-model selection from archived labels."""

from functools import lru_cache

# Recognition vocabulary from the pinned legacy archive format, not a provider allowlist.
KNOWN = (
    "SD 1.4",
    "SD 1.5",
    "SD 1.5 Hyper",
    "SD 2.0",
    "SD 2.1",
    "SDXL 0.9",
    "SDXL 1.0",
    "SDXL Turbo",
    "SDXL Lightning",
    "Pony",
    "Illustrious",
    "NoobAI",
    "Flux.1 D",
    "Flux.1 S",
    "Flux.1 Krea",
    "Flux.1 Kontext",
    "Anima",
    "ZImageTurbo",
    "MiniMax H3",
    "Krea 2",
    "YuE2",
    "YuE2-3B",
    "LTXV",
    "LTXV 2.3",
    "LTXV 2.5",
    "Seedance",
    "Grok",
    "Nano Banana",
    "Veo 3",
    "Hunyuan Video",
    "Wan Video 14B i2v 480p",
    "Wan Video 14B i2v 720p",
    "Wan Video 14B t2v",
    "Wan Video 2.2 I2V-A14B",
    "Wan Video 2.2 T2V-A14B",
    "Wan Video 2.2 TI2V-5B",
    "Wan Video 2.5 I2V",
    "Wan Video 2.5 T2V",
    "Wan Video 2.7",
    "Wan Video 3.0",
)


@lru_cache(maxsize=2048)
def model_labels(raw: str | None) -> tuple[str, ...]:
    if not raw or len(raw) > 200 or not raw.isprintable():
        return ()
    label = raw.strip()
    if not label or label.casefold() == "unknown":
        return ()
    if " | " in label:
        return tuple(
            dict.fromkeys(
                part
                for raw_part in label.split(" | ")
                if (part := raw_part.strip()) and part.casefold() != "unknown"
            )
        )
    if label in KNOWN:
        return (label,)
    solutions: dict[int, tuple[tuple[str, ...], ...]] = {len(label): ((),)}
    for offset in range(len(label) - 1, -1, -1):
        matches: list[tuple[str, ...]] = []
        for word in KNOWN:
            if label.startswith(word, offset):
                for tail in solutions.get(offset + len(word), ()):
                    matches.append((word, *tail))
                    if len(matches) >= 2:
                        break
                if len(matches) >= 2:
                    break
        if matches:
            solutions[offset] = tuple(matches)
    choices = solutions.get(0, ())
    return tuple(dict.fromkeys(choices[0])) if len(choices) == 1 else (label,)


def matches_model(value: str | None, requested: tuple[str, ...]) -> bool:
    return not requested or not set(model_labels(value)).isdisjoint(requested)
