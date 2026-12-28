"""Stops a video in the middle: long steps ask here whether they should still go on.

The runner opens a switch for every video. Whoever starts something long in the same thread
tells the switch how to break it off: kill ffmpeg, cut the connection to the model.
"""

import contextlib
import threading
from collections.abc import Callable, Iterator


class Stopped(Exception):
    """The user has stopped this video. Nothing was written."""


class Switch:
    def __init__(self):
        self.is_pressed = False
        self._breaks: list[Callable[[], None]] = []
        self._lock = threading.Lock()

    def press(self) -> None:
        with self._lock:
            self.is_pressed = True
            breaks = list(self._breaks)
        for break_off in breaks:
            break_off()

    def add(self, break_off: Callable[[], None]) -> None:
        with self._lock:
            self._breaks.append(break_off)
            is_late = self.is_pressed
        if is_late:
            break_off()


_thread = threading.local()


@contextlib.contextmanager
def listen_to(switch: Switch) -> Iterator[None]:
    """Everything this thread does inside can be stopped with the switch."""
    _thread.switch = switch
    try:
        yield
    except Exception as error:
        # A killed ffmpeg or a cut connection looks like a failure, but it is what the user wanted.
        if switch.is_pressed:
            raise Stopped from error
        raise
    finally:
        _thread.switch = None
    if switch.is_pressed:
        raise Stopped


def check() -> None:
    switch = getattr(_thread, "switch", None)
    if switch and switch.is_pressed:
        raise Stopped


def on_stop(break_off: Callable[[], None]) -> None:
    switch = getattr(_thread, "switch", None)
    if switch:
        switch.add(break_off)
