---
name: media-generation
description: Create images, audio, and simple video from scripts using open tools such as FFmpeg, Pillow, and matplotlib. Use for offline media production in the repo.
---

# Media generation (offline tools)

1. Pick the tool: Pillow for images, matplotlib for charts, FFmpeg for video and audio.
2. Keep the output size and frame rate fixed and stated in the script.
3. Write the script in the repo and run it. Save output under `media/`.
4. Run `python -m agent.visual <file>` and check the frames before you report success.
5. Keep files small. Telegram limits uploads to 50 MB.
