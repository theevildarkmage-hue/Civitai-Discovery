# P7 — Official apps and feature parity

Status: in progress. Daily Gallery Popular is the first verified checkpoint, not a phase exit. There was no live Civitai or Supabase traffic for this checkpoint. All browser fixtures use an owned loopback server and synthetic media.

| Legacy workflow and reference | Replacement evidence | Disposition |
|---|---|---|
| Popular totals reactions over the selected block and opens the strongest work. Casefold the creator and sort time and name ties consistently. Legacy tests/popular_ranking.py and discovery/history.py build_artist_index. | tests/integration/test_archive_gallery.py; tests/e2e/test_daily_gallery.py | Verified for available, allowed artwork. |
| Chicago day and morning/evening windows, including daylight savings and exact boundary exclusivity. Legacy discovery/history.py and tests/half_day_blocks.py. | Existing archive DST tests; gallery range fixture and browser half-day switch | Verified. |
| Artwork detail opens at the representative and navigates the selected creator's works newest first. Legacy discovery/history.py artists_page and artist_images. | Browser detail, image decode, older/newer, close focus restoration; unit filter denials | Verified for rating and availability filters. Additional legacy navigation and visibility features remain. |
| Independent package, optional activation, app lifecycle, loading, unavailable, empty, paging and global settings. | Chromium install, review consent, reload, disable/re-enable, simulated 503, pagination and tablet rating update. | Verified for the initial capability. Actual gallery cover previews and video presentation remain. |
| Followed and New to You order the whole selected window using owner identity and social signals. Legacy tests/gallery_views.py. | Pending. | Preserve owner/followed/reacted ordering, stable remainder, and exclusion in New to You. |
| For You and Emerging use taste signals and follower eligibility, avoid volume bias, and use a consistent representative. Legacy tests/gallery_views.py, tests/foryou_volume_balance.py and discovery/taste.py. | Pending. | Keep the legacy algorithms and characterize older, missing or stale signals. |
| Time Machine, My Profile, Community. | Pending. | Implement in that order after Daily Gallery's exit. |

Popular and artwork navigation are shared data-only SDK features. The manifest can be built with the prebuilt package script. Screen and navigation payloads never return upstream URLs, credentials or raw rows. The media relay handles detail requests separately and checks active app, current selection, availability and rating upon admission and delivery. Its current per-app concurrency budget is one, so gallery list cards do not fire parallel cover requests. Add a bounded cover queue before claiming visual parity.

Verification: 75 regressions passed after format, lint, types, dependency/privacy guard and shell build. The prebuilt package passed its integrity check. Visually inspected the gallery and navigable detail screenshots at 1440, 768 and 390 pixels. No horizontal overflow in screenshots or browser measurement.

Next: build on the [social compatibility notes](p7-social-recon.md) and expose mediated, independently consented personal gallery signal reads. Port Followed and New to You, test full-window ordering and paging, and implement For You/Emerging with known-vs-unknown follower counts and separate similarity fixtures. Complete visible cover cards, video, account/model/tag filters and social write parity before advancing. Prove actual user workflows via the same independent package, without using Supabase during the deferral.
