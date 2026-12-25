# Nowzuka Studio

A WanGP tab that makes realistic Instagram videos with a voice, from 5 to 60 seconds, on a 6 GB graphics card and 24 GB of RAM.

1. **Voice:** OmniVoice speaks your words first. If they do not fit the chosen length, you are told before any video work starts.
2. **Video:** MiniMax H3 HyperFlow 14B makes joined 5-second parts. One line of the idea is one scene.
3. **Finish:** FFmpeg fills the Instagram frame, mixes the voice over the location sound and cuts to the exact length. The file ends in `_instagram.mp4`, beside the original in WanGP's outputs folder.

| Quality | Reel is generated at | Decoded at | Finished at |
| --- | --- | --- | --- |
| Draft | 480x832 | 480x832 | 1080x1920 |
| High clarity | 480x832 | 960x1664 | 1080x1920 |
| Ultra clarity | 736x1280 | 1472x2560 | 1080x1920 |

**Person on camera speaks** draws the lips to the recorded voice. Lip sync is not guaranteed. Models download on first use.

Enable the tab in **Apps & PlugIn Manager** and restart WanGP. In **Configuration > Performance**, keep **Smart Inputs Chunker** on **Auto**.

Recent choices are kept in `settings/nowzuka_studio.json` on your PC (not in Git) and avoided. Edit the lists in `director.py` to add your own.

WanGP is by DeepBeepMeep and is used under the WanGP Community License 2.0 (see `LICENSE.txt`).
