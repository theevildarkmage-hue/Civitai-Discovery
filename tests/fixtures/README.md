# Synthetic media fixtures

`solid-color-video.b64` and `recovery-video.b64` contain only generated test patterns. They do not contain account data, user artwork, or source URLs. The playback recovery tests decode the latter as an ordinary MP4 through the loopback relay and use its native byte ranges. No FFmpeg install is needed to run the tests.

To regenerate the recovery fixture, capture the output of the following command and encode the resulting bytes as Base64.

```text
ffmpeg -f lavfi -i testsrc2=size=384x216:rate=16 -t 10 -c:v libx264 -crf 26 -preset medium -pix_fmt yuv420p -movflags +faststart test-pattern.mp4
```
