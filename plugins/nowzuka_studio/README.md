# Nowzuka Studio

A WanGP tab that turns one idea into a realistic video. It only shows what suits a 6 GB graphics card and 24 GB of RAM.

| Model | Length | Sound | Notes |
| --- | --- | --- | --- |
| MiniMax H3 HyperFlow 14B | 5, 10 or 15 seconds | Yes | About 20 GB or more to download on first use. Uses the small text encoder. |
| Wan 2.1 14B with a 4-step accelerator | 5 seconds | No | Uses the regular Wan 2.1 model and a small accelerator file. |

Enable it in **Apps & PlugIn Manager** and restart WanGP. In **Configuration > Performance**, keep **Smart Inputs Chunker** on **Auto**.

Start with a 5-second **Quick test**. **Best** adds steps and doubles the width and height while decoding. 10 and 15 seconds are made as joined 5-second parts to save memory.

Each video gets its own camera, light, opening, story moment and ending. Recent choices are kept in `settings/nowzuka_studio.json` on your PC (not in Git) and avoided. Edit the lists in `director.py` to add your own.

WanGP is by DeepBeepMeep and is used under the WanGP Community License 2.0 (see `LICENSE.txt`).
