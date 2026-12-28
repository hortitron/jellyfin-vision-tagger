# Troubleshooting

**Ollama does not answer.** Check `curl http://127.0.0.1:11434/api/version`. In Docker on Linux see [Installation](installation.md#linux).

**The model cannot look at pictures.** Choose a model with "vision" on ollama.com, for example `qwen3-vl:4b-instruct`.

**Out of memory, or very slow.** Take a smaller model or fewer frames. When memory runs out, the program tries again with half of the frames. Look at `ollama ps`: if a part of the model works on the CPU, it does not fit into the GPU. A smaller frame width does not help, because models resize frames themselves.

**The status is "refused".** The model declined to describe the frames, and nothing was written. Open the video, choose another model and press **Describe**. All such videos are in **Libraries > Not finished**.

**The description is wrong.** Models invent details, small ones more often. Try `--preset max`, a bigger model, scene changes instead of even frames, or speech for talks and dialogues. Clear names of files and folders help too.

**The answer is cut or not JSON.** The context is too small. A frame takes up to 1100 tokens, so 12 frames need about 16000 with the text. Raise the context in **Frames**. Models with a "thinking" mode spend the answer on thinking: choose the `instruct` variant.

**Jellyfin shows old data.** Open the library menu, **Scan library**, **Replace all metadata**. If data from the internet wins, use [Put my data first](jellyfin.md#your-data-before-data-from-the-internet).

**No permission to write.** The user of the program needs write access to the folder. In Docker set `PUID` and `PGID` in `.env`, and do not mount the folder with `:ro`.

**The file is not complete yet.** The video is still being downloaded or copied. Wait until it is finished and start the job again.

**A video is skipped.** `jvt FOLDER --check` shows why. An NFO of another program is never replaced without `--overwrite-foreign`.

**Start again from zero.** `jvt FOLDER --clean` deletes only the files this program made. The settings are in `~/.config/jellyfin-vision-tagger`.
