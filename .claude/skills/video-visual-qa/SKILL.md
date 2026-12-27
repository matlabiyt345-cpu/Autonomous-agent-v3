---
name: video-visual-qa
description: Check a rendered video or image for visual problems by extracting frames with FFmpeg and inspecting them. Use after any video or image is produced.
---

# Video and image visual QA

1. Run `python -m agent.visual <file> 3` to extract frames. For an image, the file itself is used.
2. Open each frame with the Read tool.
3. Check: text legibility, clipping at edges, overlapping elements, blur, missing elements, wrong colors, and frozen frames.
4. Report PASS or FAIL with up to four short findings.
5. On FAIL, fix the source and render again, then check again.
