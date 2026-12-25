# Nowzuka Studio

A WanGP tab that turns one idea into a 5, 10 or 15 second video with sound, using MiniMax H3.

## First use

1. Open **Apps & PlugIn Manager**, find **Nowzuka Studio** under **Available Locally**, enable it and restart WanGP.
2. On a PC with 24 GB of RAM or less, set the H3 **Text Encoder** to **Distilled Qwen3-VL-4B** (about 5 GB) in the model's configuration. The usual INT8 one is about 27 GB. The smaller one can miss prompt details.
3. Start with 5 seconds and the lightest model. Move to 15 seconds once that works.

## How it varies videos

Each video draws a style, camera move, light, opening, story turn and ending. Recent choices are kept in `settings/nowzuka_studio.json` on your PC (not in Git) and avoided. Add your own options to the lists in `director.py`.

Prompts change direction and style. They do not retrain the model or guarantee a unique result.

WanGP is by DeepBeepMeep and is used under the WanGP Community License 2.0 (see `LICENSE.txt`).
