"""Read-only artifact access and the Session Manager's macOS clipboard and Ghostty actions."""

import os
from pathlib import Path
import subprocess
import sys


def _absolute_path(path: str) -> Path:
    if not path or "\x00" in path or not Path(path).is_absolute():
        raise ValueError("Transcript path is missing or is not absolute.")
    return Path(path)


def read_transcript(path: str) -> str:
    """Load readable text without allowing indexed content to control the terminal."""
    artifact = _absolute_path(path)
    try:
        text = artifact.read_text(encoding="utf-8")
    except UnicodeError as error:
        raise ValueError("Transcript is not valid UTF-8 text.") from error
    return "".join(char for char in text if char.isprintable() or char in "\n\t")


def estimated_tokens(path: str | None) -> int | None:
    """Pi's chars/4 token estimate, from the file size so a preview costs one stat."""
    try:
        return -(-_absolute_path(path or "").stat().st_size // 4)
    except (OSError, ValueError):
        return None


def copy_transcript_path(path: str) -> None:
    """Copy the recorded absolute path verbatim; never invoke a shell."""
    _absolute_path(path)
    copy_text(path)


def copy_text(text: str) -> None:
    """Hand text to the macOS clipboard as data; never invoke a shell."""
    if sys.platform != "darwin":
        raise OSError("Clipboard copying is supported on macOS only.")
    try:
        result = subprocess.run(
            ["pbcopy"], input=text.encode("utf-8"), capture_output=True, timeout=3,
        )
    except FileNotFoundError as error:
        raise OSError("Clipboard unavailable: pbcopy was not found.") from error
    except subprocess.TimeoutExpired as error:
        raise OSError("Clipboard copy timed out. Try again.") from error
    if result.returncode:
        raise OSError("Clipboard copy failed. Check that the macOS clipboard is available.")


# The shell line arrives as an argument, so it is typed into the new tab as data
# rather than spliced into AppleScript source.
GHOSTTY_TAB_SCRIPT = """on run argv
    tell application "Ghostty"
        set config to new surface configuration
        set initial input of config to (item 1 of argv) & linefeed
        new tab in front window with configuration config
    end tell
end run"""


def in_ghostty() -> bool:
    """Whether this terminal is a Ghostty window on macOS, which can open a sibling tab."""
    return sys.platform == "darwin" and os.environ.get("TERM_PROGRAM") == "ghostty"


def run_in_ghostty_tab(command: str) -> None:
    """Type a shell line into a new tab of the front Ghostty window, whose shell stays open after it."""
    try:
        result = subprocess.run(["osascript", "-e", GHOSTTY_TAB_SCRIPT, command],
                                capture_output=True, timeout=30)  # Room for macOS's first Automation prompt.
    except FileNotFoundError as error:
        raise OSError("Ghostty tabs need osascript, which was not found.") from error
    except subprocess.TimeoutExpired as error:
        raise OSError("Ghostty did not answer. Try again.") from error
    if result.returncode:
        raise OSError("Could not open a Ghostty tab. Allow automation of Ghostty in System Settings › Privacy.")
