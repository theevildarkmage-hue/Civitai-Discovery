from discovery_core.media_availability import (
    MAX_EVIDENCE,
    MISSING_TTL,
    MediaAvailability,
    MediaScope,
)


def test_confirmed_absence_is_bounded_and_scoped_to_exact_source() -> None:
    now = [50.0]
    evidence = MediaAvailability(lambda: now[0])
    scope = MediaScope(1, "daily-gallery", ("2025-01-01", "all"))
    candidate = (7, "https://image.civitai.com/example/old.png", "image")
    evidence.remember(scope, candidate)
    assert evidence.known(scope) == {candidate}
    assert (7, "https://image.civitai.com/example/new.png", "image") not in evidence.known(scope)
    assert not evidence.known(MediaScope(2, scope.app, scope.view))
    assert not evidence.known(MediaScope(1, "time-machine", scope.view))
    assert not evidence.known(MediaScope(1, scope.app, ("2025-01-02", "all")))
    now[0] += MISSING_TTL - 1
    assert evidence.known(scope) == {candidate}
    now[0] += 1
    assert not evidence.known(scope)

    for ident in range(MAX_EVIDENCE + 1):
        evidence.remember(scope, (ident + 1, candidate[1], "image"))
    assert len(evidence.known(scope)) == MAX_EVIDENCE
    assert (1, candidate[1], "image") not in evidence.known(scope)
