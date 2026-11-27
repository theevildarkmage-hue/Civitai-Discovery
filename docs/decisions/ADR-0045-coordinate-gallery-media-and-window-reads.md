# ADR-0045 — Coordinate Gallery media and window reads

Status: implemented, pending combined full acceptance.

The pinned v3 `static/app.js:setGalleryMedia` saves the media preference before refreshing the already open view. The v4 Gallery also lets someone stage a different date or time before choosing Show artists. Previously that button and the asynchronous media save could each start a projection, canceling one and briefly using the wrong window or filter.

The shell keeps at most the latest explicit submitted window while the bounded core preference write is pending. It queries that window once the preference has resolved, using the saved value on success or the previous value on failure. Without an explicit submission, it reapplies the saved filter to the displayed window and retains any unsubmitted date or time. Leaving the view retires the operation's presentation. The scoped core preference API, artwork admission, and projection freshness checks are unchanged.

The owned-browser scenarios hold the PUT with the original cards visible, submit another window, then require exactly one GET using the requested window and committed filter. They still fail on an unexpected aborted archive request. The separate preferences browser keeps a staged date visible while a media change refreshes the existing results and still checks persistence and rejected writes. Startup-navigation tests continue to require cancellation of displaced reads where appropriate.
