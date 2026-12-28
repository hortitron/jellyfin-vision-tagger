# jellyfin-vision-tagger

**Titles, descriptions, tags and artwork for videos that no online database knows.** For people who keep a [Jellyfin](https://jellyfin.org) library of personal video: family films, trips, talks, club recordings, own series.

A vision LLM in [Ollama](https://ollama.com) looks at frames of each video on your own computer. The program writes an NFO file and pictures next to the video, and Jellyfin reads them. Nothing is sent to a cloud.

[Українською](README.uk.md) · [Installation](docs/installation.md) · [Jellyfin](docs/jellyfin.md) · [Own prompts](docs/prompts.md) · [Troubleshooting](docs/troubleshooting.md)

![The admin page: list of videos, frames with notes of the model, the text](docs/images/video.jpg)

## Quick start

You need Docker and [Ollama](https://ollama.com/download).

```bash
git clone https://github.com/hortitron/jellyfin-vision-tagger.git && cd jellyfin-vision-tagger
```

```bash
cp .env.example .env   # open .env and set a password and the folder with your videos
```

```bash
docker compose up -d
```

Open <http://127.0.0.1:8099>. If this port is taken, set `JVT_PORT` in `.env`. In **Models** download `qwen3-vl:8b-instruct` or a smaller one, in **Libraries** connect `/media`, then press **+** in **Jobs**.

Prefer the command line? No Docker needed:

```bash
pip install git+https://github.com/hortitron/jellyfin-vision-tagger.git
jvt "/path/to/videos"
```

Try it on a copy of a few videos first and look at the result.

## How it works

```mermaid
flowchart LR
  V[Video] --> F[Frames<br>ffmpeg]
  V -. optional .-> S[Speech<br>Whisper]
  F --> M[Vision model<br>Ollama]
  S -.-> M
  N[File name, folders,<br>date, previous episode] --> M
  M --> O[NFO + pictures<br>next to the video]
  O --> J[Jellyfin]
```

1. ffmpeg takes frames: evenly or where scenes change, more of them from the beginning, without the first and last seconds.
2. The model gets the frames, with a number above each of them, and the known facts: file name, folders, date, length, number of the episode, plot of the previous episode.
3. In one pass it writes the description at once. In two passes it first notes who is in every frame and what changed, then a second model turns the notes into a story.
4. The program writes `video.nfo`, a poster, a thumbnail and backdrops. Blurred and dark frames are not used for pictures.

**Series stay series.** `Show/Season 1/Show S01E02.mkv` gets an episode NFO, and the show and the season get their own. Files are never renamed or moved, and a missing episode number is never invented.

**Your own files are safe.** NFO files and pictures made by hand or by another program are not overwritten. `--clean` deletes only what this program made.

## What it can do

- Six kinds of video with their own instructions: series, films, talks, events, travel, screen recordings. Everything else is general.
- Admin page in 20 languages: all frames of a video with notes, the people in it, the text to edit, repeat on another model.
- Jobs: press **+**, choose a library or some folders, the model, the preset, the prompts and the language for this job only. Pause, stop after the current video, stop now, or remove a single video.
- Live progress: every step with its time, and the words of the model while it is writing.
- Prompt editor with own sets and a test on one video before anything is written.
- Search in Wikipedia and TMDb for known titles, optional. The model gets the text as a hint.
- Isolation from the internet with one check box.
- Description in any language the model knows.
- Speech recognition with a local Whisper model, optional. Only the seconds around the frames are recognised, so a long video does not take long.
- Links: `jvt "https://..."` downloads with yt-dlp, then describes.
- Several Jellyfin servers: after the work each of them reads the new files.
- One button in Jellyfin settings: your NFO files come before data from the internet, for one library only, with a preview and undo.

## Settings

The command line and the admin page share one file: `~/.config/jellyfin-vision-tagger/config.toml`, or `/config/config.toml` in Docker.

| Preset | Frames | Passes | Context | For |
|---|---|---|---|---|
| `fast` | 6 | 1 | 12K | a first look, short clips |
| `normal` | 12 | 1 | 20K | most videos |
| `max` | 20 | 2 | 32K | films, series, many people |

| Setting | Standard | Meaning |
|---|---|---|
| `ollama.vision_model` | `qwen3-vl:8b-instruct` | looks at the frames |
| `ollama.writer_model` | same model | writes the text in the second pass |
| `ollama.big_model` | same model | looks at the frames in `max` |
| `frames.count` | 12 | frames from one video |
| `frames.method` | `uniform` | `uniform` or `scenes` |
| `frames.dense_start` | `true` | a third of the frames from the first quarter |
| `frames.skip_start_percent`, `skip_end_percent` | 3, 5 | parts without frames |
| `frames.width` | 1280 | below about 1280 px you lose details and save no time |
| `output.language` | `English` | language of the result |
| `output.images`, `folder_covers` | `true` | write pictures, make covers of folders |
| `output.collection` | `folder` | videos of one folder become one collection, `none` turns it off |
| `speech.enabled`, `speech.model` | `false`, `small` | Whisper |
| `lookup.enabled`, `wikipedia`, `tmdb_key` | `false`, `en`, empty | search in Wikipedia, and in TMDb with your own key |
| `network.isolated` | `false` | no connections outside your own network |
| `[[jellyfin]]` | none | one section for each server: `name`, `url`, `api_key`, `rescan_after` |

Environment variables win over the file: `OLLAMA_URL`, `JVT_HOST`, `JVT_PASSWORD`, `JVT_ISOLATED`, `JVT_HOME`. `JELLYFIN_URL` and `JELLYFIN_API_KEY` add one more server to the list.

### Command line

```bash
jvt FOLDER                    # videos without metadata
jvt FOLDER --preset max       # better and slower
jvt FOLDER --check            # show what is done, change nothing
jvt VIDEO --dry-run           # print the NFO, write nothing
jvt FOLDER --redo             # do our own results again
jvt FOLDER --search           # look up known titles first
jvt FOLDER --isolated         # nothing goes to the internet
jvt FOLDER --clean            # delete what this program made, asks first
jvt FOLDER --push             # covers and Jellyfin only, no model
jvt serve                     # admin page
```

## Which model

Sizes are downloads from ollama.com. With frames in the context a model takes 2-4 GB more.

| Memory for the model | Try | Download |
|---|---|---|
| 8 GB | `qwen3-vl:4b-instruct` | 3.3 GB |
| 12 GB | `qwen3-vl:8b-instruct` | 6.2 GB |
| 16 GB | `gemma4:12b` | 8.0 GB |
| 32 GB | `qwen3.8:27b` | 17.7 GB |
| 32 GB | `qwen3-vl:30b-a3b-instruct` | 19.6 GB |

Small models mix up people and miss movement. Two passes help them, a bigger model helps more.

## Choice of models and privacy

**Everything is local.** Frames go only to the Ollama address you set. The page loads no fonts, scripts or statistics from other sites.

**The internet is used only when you ask for it:**

- to download a model, or a video by link;
- to download the Whisper model at the first use of speech recognition;
- to search in Wikipedia and TMDb, off by default. The name of the file or series and a few words about the subject leave the computer, frames and videos never do.

**Isolate from the internet** switches all of this off. Then only addresses in your own network are allowed, and cloud models of Ollama are refused. Ollama and Jellyfin are separate programs with their own settings: this check box does not restrict them.

**The choice is yours.** Any vision model in your Ollama can be used, nothing is blocked. The page suggests a few usual and a few uncensored ones to start with. The usual ones avoid some topics and sometimes refuse a harmless video by mistake. Community models marked "uncensored" or "abliterated" refuse less, but invent details more easily. A refusal is never written into the NFO: the video gets the status "refused" and can be repeated with another model.

**The admin page** listens on 127.0.0.1 only. For another address a password is required. Jellyfin keys are kept in a file only you can read, are never shown whole and never go to another server.

## Compared with the standard Jellyfin scrapers

| | TheMovieDb, OMDb | jellyfin-vision-tagger |
|---|---|---|
| Published films and shows | the right choice | not needed |
| Personal video | finds nothing or a wrong film | describes what is in the frames |
| Source | people | a model, it can be wrong |
| Names of actors | yes | only if they are in the file name or folder |
| Internet | needed | not needed |
| Speed | seconds | from half a minute to several minutes a video |

They work well together: scrapers for films, this program for the library with your own video.

## FAQ

**Does it recognise people?** No. It describes visible traits and uses names only from file names, folders and speech.

**Can I run it without a GPU?** Yes, with a small model and patience: minutes, not seconds, for each video.

**Will it change my videos?** No. It only adds files next to them.

**Can I edit the result?** Yes, on the page of the video. An edited text is not overwritten by `--redo` and not deleted by `--clean`. If you edit the NFO in another program, delete the comment `jellyfin-vision-tagger` in it, and the file counts as yours.

**Is it a Jellyfin plugin?** No, a separate program next to Jellyfin. They talk through the API key and the files next to the videos.

**My language is translated badly.** The texts of the page were translated without native speakers. They are in `src/jellyfin_vision_tagger/web/locales`, corrections are welcome.

**Does it work with Kodi, Emby or Plex?** Kodi and Emby read similar NFO files, but only Jellyfin is tested.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). License: [MIT](LICENSE). htmx is included under [0BSD](src/jellyfin_vision_tagger/web/static/htmx.LICENSE). Screenshots show *Tears of Steel* and *Sintel*, (CC) Blender Foundation, [mango.blender.org](https://mango.blender.org), [durian.blender.org](https://durian.blender.org).
