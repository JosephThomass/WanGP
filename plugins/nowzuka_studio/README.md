# Nowzuka Studio

A WanGP tab that makes, extends, edits and repairs realistic Instagram videos on a 6 GB graphics card and 24 GB of RAM.

**Open it:** double-click `Nowzuka Studio.bat` in the WanGP folder. It starts WanGP when needed and opens the studio in a window of its own. In a browser the address is `http://localhost:7860/nowzuka/`.

**Models** (Picture tab)
- *Wan large* looks the most real and is slow. *Wan small* is for fast drafts. Both make 5-second shots and cut them together for longer videos.
- *MiniMax H3* adds generated sound, lip sync, Extend and Fix this part. It downloads about 20 GB the first time.

**Make**
- *New video:* 5 to 60 seconds. One line of the idea is one scene. H3 HyperFlow 14B makes joined 5-second parts.
- *Extend a video:* adds 5 to 30 seconds that continue from the last two seconds. The original is kept and the two are joined.
- *Camera and Main person:* choose close, full view or a scene without people, and describe the person once for every shot.
- *Film look:* Natural, Cinematic, Warm and festive or Moody: colour grade, glow, vignette and grain. The Edit page adds it, and an animated title, to any finished video.
- *Voice:* a narrator, or **Person on camera speaks**, which also moves the lips with TaoMate-FVSR (MiniMax H3 makes its own lip sync). English, Hindi and Malayalam.
- *Sound:* background sounds, music, or your own file. They dip while the voice speaks. For Wan they are made separately with Stable Audio 3, which cannot see the picture, so they follow your description. **Add sound to a video** does the same for a finished video.

**Edit**
- Step through frames, draw on one or several, replace bad frames with the frame before, or delete them.
- *Fix this part:* choose up to 5 seconds, paint over the bad area if only that should change, and describe how it should look. H3 redraws it and only the chosen frames and area are replaced.
- Trim, colour, sharpening, volume and text. Hindi and Malayalam text works.

**Learn**
- Rate a finished video. Styles, cameras, light and story moments you like are used more often, and disliked ones less.
- *Always follow* adds your own rules to every new video.
- *Training clips* collects videos with a description beside each one, in `nowzuka_training` in the outputs folder. This does not train the model: that needs a separate run on a larger graphics card. Use only clips you have the right to use.

| Resolution | Reel is generated at | Decoded at | Finished at |
| --- | --- | --- | --- |
| 720p | 480x832 | 480x832 | 720x1280 |
| 1080p | 480x832 | 960x1664 | 1080x1920 |
| 1080p Ultra | 736x1280 | 1472x2560 | 1080x1920 |

Finished files are named `nowzuka_...mp4` in WanGP's outputs folder. Models download on first use. In **Configuration > Performance**, keep **Smart Inputs Chunker** on **Auto**.

Recent choices, ratings and rules are kept in `settings/nowzuka_studio.json` on your PC, not in Git. Recent camera and light choices are avoided. Edit the lists in `director.py` to add your own.

WanGP is by DeepBeepMeep and is used under the WanGP Community License 2.0 (see `LICENSE.txt`).
