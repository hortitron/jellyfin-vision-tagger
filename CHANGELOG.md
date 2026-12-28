# Changelog

## 0.1.1

- A text is written to an item in Jellyfin only when its whole path inside the library matches. Before, a unique file name was enough, so the text could get to a video of another series.
- Titles of episodes no longer repeat the series and the season.
- The date in an MKV file is the day of its conversion, so it is not used as the recording date any more.
- Docker: `JVT_PORT` chooses the port, and the page shows the right command for speech recognition.

## 0.1.0

First release.

- Command line `jvt` and an admin page over the same core and one settings file. The page is in 20 languages.
- Page of a video: its frames, notes of the model, people, and the text to edit.
- Presets `fast`, `normal`, `max`; one or two passes; frames evenly or at scene changes.
- NFO files and artwork for videos, episodes, seasons and series; covers of collections.
- Jobs: a form with its own choice of folders, model, preset, prompts and language; pause, stop after the current video, stop now, remove one video.
- Live steps of the current video with the words of the model while it is writing.
- Every frame has a visible number for the model, so that notes stay with their frames.
- Videos that are still being downloaded are recognised and skipped.
- The time left follows the model of the job and is corrected after every video.
- Models can be downloaded and deleted from the page.
- Refusals of a model are a separate status and can be repeated with another model.
- Prompt templates with own sets and a test on one video.
- Optional speech recognition with Whisper around the frames, download by link with yt-dlp, search in Wikipedia and TMDb.
- Isolation from the internet.
- Jellyfin: one or more servers, choice of a library, rescan, local data before data from the internet with a preview and undo.
