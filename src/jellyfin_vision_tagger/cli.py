"""Command line.

jvt FOLDER             describe the videos that have no metadata yet
jvt VIDEO              one video
jvt "https://..."      download with yt-dlp, then describe
jvt FOLDER --check     show what is done, change nothing
jvt FOLDER --clean     delete the files this program made (asks first)
jvt FOLDER --push      covers and Jellyfin only, no model
jvt serve              admin page
"""

import argparse
import os
import sys
from pathlib import Path

from . import __version__, storyboard
from .artwork import write_folder_covers
from .cleanup import files_to_clean
from .config import PRESETS, Config, apply_preset, load_config
from .download import DownloadError, download, is_link
from .jellyfin import JellyfinError
from .library import find_videos
from .network import Isolated, check_internet
from .nfo import FOREIGN, MISSING, OURS, nfo_path, read_state
from .ollama import Ollama, OllamaError
from .runner import Job, Runner, WorkRules, needs_work, update_jellyfin
from .store import Store

FILES_SHOWN = 15
YES = ("y", "yes", "д", "да", "т", "так")


class UsageError(Exception):
    """The command cannot be done. The text is shown to the user."""


def main() -> int:
    arguments = sys.argv[1:]
    if arguments[:1] == ["serve"]:
        return serve(arguments[1:])

    options = read_options(arguments)
    config = load_config()
    apply_options(config, options)
    try:
        if options.check:
            check(options, config)
        elif options.clean:
            clean(options)
        elif options.push:
            push(options, config)
        else:
            return tag(options, config)
    except KeyboardInterrupt:
        print("\nStopped")
        return 130
    except (UsageError, DownloadError, Isolated, OllamaError, JellyfinError) as error:
        print(f"Error: {error}")
        return 1
    return 0


def tag(options: argparse.Namespace, config: Config) -> int:
    # Step 1. Collect the videos.
    jobs = collect_jobs(options, config)
    if not jobs:
        print("Nothing to do: every video already has metadata. Use --redo to do them again.")
        return 0

    # Step 2. Make sure that the models are there.
    prepare_models(config)
    print_settings(config, len(jobs))

    # Step 3. Work.
    if options.dry_run:
        return dry_run(jobs, config)
    runner = Runner(config, Store())
    runner.add(jobs)
    progress = runner.run()
    print(f"Done {progress.done}, refused {progress.refused}, failed {progress.failed}")
    return 1 if progress.refused or progress.failed else 0


def collect_jobs(options: argparse.Namespace, config: Config) -> list[Job]:
    rules = WorkRules(options.redo, options.redo_other_model, options.overwrite_foreign)
    jobs = []
    for target in options.targets:
        if is_link(target):
            root = download_folder(config)
            check_internet()
            videos = download(target, root)
        else:
            path = existing_path(target)
            root = path if path.is_dir() else path.parent
            videos = find_videos(path)
        for video in videos:
            if needs_work(video, rules, config.ollama.vision_model):
                jobs.append(Job(video=video, root=root, overwrite_foreign=options.overwrite_foreign))
    return jobs


def prepare_models(config: Config) -> None:
    ollama = Ollama(config.ollama.url)
    names = [config.ollama.vision_model]
    if config.frames.two_pass and config.ollama.writer_model:
        names.append(config.ollama.writer_model)
    for name in names:
        if not ollama.has_model(name):
            print(f"Downloading the model {name}, this happens once")
            for status, percent in ollama.pull(name):
                print(f"\r  {status[:40]:<40} {percent:3d}%", end="", flush=True)
            print()
    if not ollama.can_see(config.ollama.vision_model):
        raise UsageError(f"{config.ollama.vision_model} cannot look at pictures. Choose a model with vision.")


def print_settings(config: Config, video_count: int) -> None:
    passes = "two passes" if config.frames.two_pass else "one pass"
    speech = ", speech" if config.speech.enabled else ""
    print(f"{video_count} videos, {config.ollama.vision_model}, {config.frames.count} frames, {passes}{speech}")


def dry_run(jobs: list[Job], config: Config) -> int:
    """Asks the model and prints the NFO, writes nothing."""
    runner = Runner(config, Store())
    for job in jobs:
        print(f"--- {job.video.name}")
        print(runner.prepare(job).nfo_text)
    return 0


def check(options: argparse.Namespace, config: Config) -> None:
    labels = {OURS: "done", FOREIGN: "other", MISSING: "new"}
    counts = {OURS: 0, FOREIGN: 0, MISSING: 0}
    for target in options.targets:
        path = existing_path(target)
        root = path if path.is_dir() else path.parent
        for video in find_videos(path):
            state = read_state(nfo_path(video))
            counts[state.owner] += 1
            model = f"  [{state.model}]" if state.model else ""
            print(f"{labels[state.owner]:<6} {video.relative_to(root)}{model}")
    print(f"done {counts[OURS]}, new {counts[MISSING]}, NFO made by others {counts[FOREIGN]}")


def clean(options: argparse.Namespace) -> None:
    files = []
    for target in options.targets:
        files += files_to_clean(existing_path(target))
    if not files:
        print("Nothing to clean")
        return

    for file in files[:FILES_SHOWN]:
        print(f"  {file}")
    if len(files) > FILES_SHOWN:
        print(f"  ... and {len(files) - FILES_SHOWN} more")
    print(f"{len(files)} files made by this program will be deleted. Videos and other files stay.")
    if not options.yes and input("Delete? [y/N] ").strip().lower() not in YES:
        print("Nothing was deleted")
        return
    for file in files:
        file.unlink(missing_ok=True)
    for target in options.targets:
        for video in find_videos(existing_path(target)):
            storyboard.delete(video)
    print(f"Deleted {len(files)} files")


def push(options: argparse.Namespace, config: Config) -> None:
    changed = []
    for target in options.targets:
        path = existing_path(target)
        root = path if path.is_dir() else path.parent
        if config.output.folder_covers:
            changed += [cover.parent for cover in write_folder_covers(root)]
        for video in find_videos(path):
            if read_state(nfo_path(video)).owner == OURS:
                changed.append(video)
    if not config.jellyfin:
        raise UsageError("No Jellyfin is connected. Add one on the admin page or set JELLYFIN_URL and JELLYFIN_API_KEY")
    push_to_servers(config, changed)


def push_to_servers(config: Config, changed: list[Path]) -> None:
    """Every server gets its turn, also when the one before does not answer."""
    problems = []
    for server in config.jellyfin:
        print(f"{server.title}: scanning the libraries")
        try:
            print(f"{server.title}: {update_jellyfin(server, changed)}")
        except JellyfinError as error:
            problems.append(f"{server.title}: {error}")
    if problems:
        raise UsageError("\n".join(problems))


def existing_path(target: str) -> Path:
    path = Path(target).expanduser().resolve()
    if not path.exists():
        raise UsageError(f"Not found: {path}")
    return path


def download_folder(config: Config) -> Path:
    if not config.download.folder:
        raise UsageError('Set the folder for downloads first: [download] folder = "..." in config.toml')
    return Path(config.download.folder).expanduser().resolve()


def read_options(arguments: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="jvt", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("targets", nargs="+", metavar="FOLDER|VIDEO|LINK")
    parser.add_argument("--version", action="version", version=__version__)

    parser.add_argument(
        "--search", action=argparse.BooleanOptionalAction, help="look for a text on Wikipedia and TMDb by the name"
    )

    parser.add_argument("--isolated", action="store_true", help="nothing goes to the internet in this run")

    actions = parser.add_mutually_exclusive_group()
    actions.add_argument("--check", action="store_true", help="show what is done, change nothing")
    actions.add_argument("--clean", action="store_true", help="delete the files this program made")
    actions.add_argument("--push", action="store_true", help="covers and Jellyfin only, no model")
    actions.add_argument("--dry-run", action="store_true", help="print the NFO instead of writing it")

    parser.add_argument("--yes", action="store_true", help="do not ask before --clean")
    parser.add_argument("--redo", action="store_true", help="do finished videos again")
    parser.add_argument("--redo-other-model", action="store_true", help="do videos of another model again")
    parser.add_argument("--overwrite-foreign", action="store_true", help="replace NFO files of others and edited ones")

    parser.add_argument("--preset", choices=tuple(PRESETS), help="ready set of frames, context and passes")
    parser.add_argument("--frames", type=int, metavar="N", help="frames per video")
    parser.add_argument("--scenes", action="store_true", help="take frames where scenes change")
    parser.add_argument("--ctx", type=int, metavar="TOKENS", help="context of the model, more needs more memory")
    parser.add_argument("--vision-model", metavar="NAME", help="model that looks at the frames")
    parser.add_argument("--writer-model", metavar="NAME", help="model that writes the text in the second pass")
    parser.add_argument("--language", metavar="NAME", help="language of the result, for example Ukrainian")
    parser.add_argument("--speech", action=argparse.BooleanOptionalAction, help="use the speech of the video")
    passes = parser.add_mutually_exclusive_group()
    passes.add_argument("--two-pass", dest="two_pass", action="store_true", default=None)
    passes.add_argument("--one-pass", dest="two_pass", action="store_false", default=None)
    return parser.parse_args(arguments)


def apply_options(config: Config, options: argparse.Namespace) -> None:
    """The preset goes first, so that a single option can correct it."""
    if options.preset:
        apply_preset(config, options.preset)
    if options.frames:
        config.frames.count = options.frames
    if options.scenes:
        config.frames.method = "scenes"
    if options.ctx:
        config.ollama.context = options.ctx
    if options.vision_model:
        config.ollama.vision_model = options.vision_model
    if options.writer_model:
        config.ollama.writer_model = options.writer_model
    if options.language:
        config.output.language = options.language
    if options.speech is not None:
        config.speech.enabled = options.speech
    if options.isolated:
        config.network.isolated = True
        os.environ["JVT_ISOLATED"] = "1"
    if options.search is not None:
        config.lookup.enabled = options.search
    if options.two_pass is not None:
        config.frames.two_pass = options.two_pass


def serve(arguments: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="jvt serve", description="Admin page")
    parser.add_argument("--host", help="address to listen on, 127.0.0.1 by default")
    parser.add_argument("--port", type=int)
    options = parser.parse_args(arguments)

    # The web part is loaded only here, so that the command line starts fast.
    from .web.app import PasswordNeeded, run_server

    config = load_config()
    try:
        run_server(options.host or config.web.host, options.port or config.web.port)
    except PasswordNeeded as error:
        print(f"Error: {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
