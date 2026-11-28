# Goal 1 evidence index

This is a scope index, not another pass count. The [requirements traceability](../requirements/traceability.md) and [behavior register](../V3_FEATURE_PARITY.md) hold the acceptance tests and their limits. IDs in the two tables are separate namespaces. An independent audit observation at an older commit is not independent execution of a new fix.

The local complete gate passed 568 tests at `934afe6`. The eight unchanged screenshot references matched that same build after an isolated light-theme recapture. Later changes have targeted receipts in the [findings ledger](INDEPENDENT_AUDIT_REMEDIATION.md). No hosted run for the stabilization candidate has been counted. Existing live evidence predates Goal 1. No live account, production or hosted Supabase access was performed in Goal 1.

## Product requirements

| ID | Local evidence recorded in traceability | Prior live / release limitation |
| --- | --- | --- |
| R01 | P6 LOCAL EVIDENCE | No separate live or hosted claim. |
| R02 | P2 EVIDENCE | No separate live or hosted claim. |
| R03 | OAUTH LIVE VERIFIED; ENROLLMENT BLOCKED | Civitai sign-in verified earlier. Hosted enrollment remains deferred. |
| R04 | P6 LOCAL EVIDENCE | No separate live or hosted claim. |
| R05 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R06 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R07 | P4 LOCAL EVIDENCE | No separate live or hosted claim. |
| R08 | LOCAL FUNCTIONAL; LIVE COMPLETENESS UNVERIFIED | Live collection completeness has not been verified. |
| R09 | FOUNDATION LOCAL AND APPLICABLE LIVE EVIDENCE | Prior live evidence is limited to the applicable rows below. |
| R10 | LOCAL WINDOWS EVIDENCE | Earlier native Windows run is not final Linux, hosted or distribution acceptance. |
| R11 | P0 EVIDENCE | No separate live or hosted claim. |
| R12 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R13 | PARTIAL LOCAL EVIDENCE | Partial local evidence. Release-scale criteria remain open. |
| R14 | NOT_STARTED | Transition remains not started. |
| R15 | P6 LOCAL EVIDENCE | No separate live or hosted claim. |
| R16 | DESIGN ONLY | Design only. Platform and performance acceptance remains open. |
| R17 | P2 EVIDENCE | No separate live or hosted claim. |
| R18 | FIXTURE VERIFIED; HOSTED DEPENDENCY DEFERRED | Local identity and outage fixtures only. Hosted authority remains deferred. |
| R19 | LOCAL AND D11 LIVE EVIDENCE | Prior read-only Civitai content-control evidence under D11. No sustained live collection proof. |
| R20 | PARTIAL; HOSTED CATALOG DEFERRED | Fixture catalog only. Real submission and hosted catalog not accepted. |
| R21 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R22 | P2 AND STARTUP LOCAL EVIDENCE | No separate live or hosted claim. |
| R23 | P2 AND GALLERY LOCAL EVIDENCE | No separate live or hosted claim. |
| R24 | P2 EVIDENCE | No separate live or hosted claim. |
| R25 | P4 LOCAL EVIDENCE | No separate live or hosted claim. |
| R26 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R27 | P0 EVIDENCE | No separate live or hosted claim. |
| R28 | LOCAL EVIDENCE | Design and local evidence. Hosted measurement is out of scope. |
| R29 | LOCAL EVIDENCE | No separate live or hosted claim. |
| R30 | P1 EVIDENCE | No separate live or hosted claim. |
| R31 | LOCAL EVIDENCE. Remaining behavior tracked per parity row. | No separate live or hosted claim. |
| R32 | LOCAL EVIDENCE. Legacy observation comparison remains open. | Legacy observation comparison remains open. |
| R33 | OPEN | See the per-row behavioral evidence below. Full independent parity certification remains open. |

## v3 behavior

Local status mirrors the register on this checkpoint. An entry marked Browser references actual-app coverage in the register, not an assertion that every listed edge case was exercised. Test identifiers and precise workflow outcomes remain in the register. Applied mutation labels identify intentionally broken code caught by an assertion, not production behavior. Blank evidence is written as not established.

| ID | Local disposition | Scope of evidence | Prior live or independent evidence |
| --- | --- | --- | --- |
| A01 | passed | Built-browser and related local evidence listed. | Earlier live configured Civitai callback and UserInfo. Independent fixture review does not verify hosted enrollment. |
| A02 | partial | Local regression references listed. | Provider-side restart and sign-out remain open. |
| A03 | passed | Local regression references listed. | Independent fixture review covered auth and outage boundaries. No hosted recheck. |
| A04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| A05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| A06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| A07 | passed | Local regression references listed. | No separate prior live or independent claim. |
| D01 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D03 | passed | Built-browser and archive integration evidence. | Exact Chicago boundaries and both clock changes checked using literal UTC fixtures. No hosted claim. |
| D04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D05 | passed | Built-browser and related local evidence listed. | Earlier live public reach samples, not completeness or authenticated ratings. |
| D06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D07 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D08 | passed | Built-browser and related local evidence listed. | Independent baseline threshold mutations exercised. |
| D09 | passed | Built-browser and related local evidence listed. | Independent baseline media projection mutations exercised. |
| D10 | passed | Built-browser and related local evidence listed. | Independent baseline model projection mutations exercised. Large-window remediation tested locally. |
| D11 | passed | Built-browser and related local evidence listed. | Earlier consented read of the three Civitai categories. Independent baseline mutations and four reproduced local controls. |
| D12 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D13 | passed | Built-browser and related local evidence listed. | Independent baseline owner/day mutations. Added seen-order mutation detected locally. |
| D14 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| R01 | passed | Built-browser and related local evidence listed. | Independent baseline ranking mutations. Negative score mutation detected locally. |
| R02 | passed | Built-browser and related local evidence listed. | Independent baseline Followed and New to You mutations. |
| R03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| R04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| R05 | passed | Built-browser and related local evidence listed. | Independent baseline slot and tie mutations. Exact v3 lane order and three weight mutations independently checked locally. |
| R06 | passed | Built-browser and related local evidence listed. | Independent baseline spacing and volume mutations. Exact v3 quality tie and its mutation checked locally. |
| R07 | passed | Built-browser and related local evidence listed. | Independent baseline Emerging thresholds and uncertainty exercised. The pinned v3 and v4 Emerging lane edge case also matched locally. See PA-03. |
| R08 | passed | Built-browser and related local evidence listed. | Independent baseline provider evidence checks. Known-tag replacement mutation detected locally. |
| R09 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| R10 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C01 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C07 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C08 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C09 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C10 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C11 | passed | Local regression references listed. | No separate prior live or independent claim. |
| C12 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C13 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T01 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P01 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| P06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M01 | fixture-only | Built-browser and related local evidence listed. | Recovery and hosted lifecycle not certified live. |
| M02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M04 | fixture-only | Built-browser and related local evidence listed. | No hosted recommendation, idempotency or quota verification. |
| M05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M06 | fixture-only | Built-browser and related local evidence listed. | No hosted moderation or report quota verification. |
| M07 | blocked | Required external evidence deferred. | Hosted Development explicitly deferred. |
| M08 | passed | Local evidence scoped in the register. | No separate prior live or independent claim. |
| M09 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M10 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S01 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S02 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S03 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S04 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S05 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S07 | partial | Built-browser and related local evidence listed. | Publication and repository-boundary hardening remains partial. |
| A08 | passed | Built-browser and related local evidence listed. | Independent baseline fixture replay coverage. No live write verification. |
| D15 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| D16 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| R11 | passed | Built-browser and related local evidence listed. | Independent baseline follower checks. Stale-at-24-hours mutation detected locally. |
| C14 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| C15 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| T06 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| M11 | passed | Local regression references listed. | No separate prior live or independent claim. |
| S08 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |
| S09 | passed | Built-browser and related local evidence listed. | No separate prior live or independent claim. |

Independent verification of the remediation and three full hosted Windows and Ubuntu runs on a single final SHA remain separate gates.
