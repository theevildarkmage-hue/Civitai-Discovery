# Studio Companion

Copy this directory to an independent development workspace and run `node build.mjs` there. The resulting dist contains exactly one app.json. For isolated SDK tests, place that output under the test profile's modules/studio-companion directory before startup. Do not edit an existing installation or run code from an installed package.

The sample exposes studio.notes and requests permission to receive studio.signal. It does not depend on Field Notes or any other implementation. Delete the subscription and permission fields to run without any granted capabilities beyond rendering the static screen.
