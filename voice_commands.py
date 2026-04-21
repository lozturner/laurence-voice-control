"""
Voice Command Registry — maps spoken commands to executable actions.
Uses fuzzy matching to handle dictation imperfections.
"""
import difflib

# Each command: (canonical phrase, action_type, payload, aliases)
COMMANDS = [
    {
        "phrase": "open",
        "aliases": ["open up", "launch", "start", "run"],
        "type": "app_launch",
        "payload": {"name": ""},  # filled dynamically from trailing words
        "needs_arg": True,
        "arg_key": "name",
    },
    {
        "phrase": "close",
        "aliases": ["close window", "shut", "exit window"],
        "type": "window",
        "payload": {"action": "close", "title": ""},
        "needs_arg": True,
        "arg_key": "title",
    },
    {
        "phrase": "change window",
        "aliases": ["switch window", "alt tab", "next window", "swap window"],
        "type": "keyboard",
        "payload": {"keys": "alt+tab", "mode": "hotkey"},
    },
    {
        "phrase": "last window open",
        "aliases": ["previous window", "go back window", "last window"],
        "type": "keyboard",
        "payload": {"keys": "alt+shift+tab", "mode": "hotkey"},
    },
    {
        "phrase": "task manager",
        "aliases": ["open task manager", "show task manager", "processes"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+shift+escape", "mode": "hotkey"},
    },
    {
        "phrase": "press start",
        "aliases": ["start menu", "open start", "windows menu", "show start"],
        "type": "keyboard",
        "payload": {"keys": "win", "mode": "hotkey"},
    },
    {
        "phrase": "open telegram",
        "aliases": ["telegram", "launch telegram", "start telegram"],
        "type": "app_launch",
        "payload": {"name": "telegram"},
    },
    {
        "phrase": "spell check",
        "aliases": ["spellcheck", "check spelling", "spelling"],
        "type": "keyboard",
        "payload": {"keys": "f7", "mode": "hotkey"},
    },
    {
        "phrase": "select all",
        "aliases": ["select all text", "select everything", "highlight all"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+a", "mode": "hotkey"},
    },
    {
        "phrase": "copy to clipboard",
        "aliases": ["copy", "copy text", "copy this", "copy that", "copy selection"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+c", "mode": "hotkey"},
    },
    {
        "phrase": "paste from clipboard",
        "aliases": ["paste", "paste text", "paste this", "paste that"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+v", "mode": "hotkey"},
    },
    {
        "phrase": "open advanced clipboard",
        "aliases": ["clipboard history", "advanced clipboard", "show clipboard",
                     "clipboard manager", "windows clipboard"],
        "type": "keyboard",
        "payload": {"keys": "win+v", "mode": "hotkey"},
    },
    {
        "phrase": "show the time",
        "aliases": ["what time is it", "time", "show time", "clock", "what's the time"],
        "type": "python",
        "payload": {"code": "import datetime; print(datetime.datetime.now().strftime('%H:%M:%S  %A %d %B %Y'))"},
    },
    {
        "phrase": "open settings",
        "aliases": ["open up the settings", "settings", "windows settings",
                     "system settings", "show settings"],
        "type": "shell",
        "payload": {"command": "start ms-settings:"},
    },
    {
        "phrase": "take me to calendar",
        "aliases": ["calendar", "open calendar", "show calendar", "take me to a calendar"],
        "type": "shell",
        "payload": {"command": "start outlookcal:"},
    },
    {
        "phrase": "take me to gmail",
        "aliases": ["gmail", "open gmail", "go to gmail", "show gmail", "email"],
        "type": "shell",
        "payload": {"command": 'start "" "https://mail.google.com"'},
    },
    {
        "phrase": "minimize all",
        "aliases": ["show desktop", "minimize everything", "desktop"],
        "type": "keyboard",
        "payload": {"keys": "win+d", "mode": "hotkey"},
    },
    {
        "phrase": "maximize window",
        "aliases": ["maximize", "full screen", "fullscreen"],
        "type": "keyboard",
        "payload": {"keys": "win+up", "mode": "hotkey"},
    },
    {
        "phrase": "minimize window",
        "aliases": ["minimize", "minimize this"],
        "type": "keyboard",
        "payload": {"keys": "win+down", "mode": "hotkey"},
    },
    {
        "phrase": "undo",
        "aliases": ["undo that", "go back", "ctrl z"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+z", "mode": "hotkey"},
    },
    {
        "phrase": "redo",
        "aliases": ["redo that", "ctrl y"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+y", "mode": "hotkey"},
    },
    {
        "phrase": "save",
        "aliases": ["save file", "save this", "save that"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+s", "mode": "hotkey"},
    },
    {
        "phrase": "new tab",
        "aliases": ["open new tab", "new browser tab"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+t", "mode": "hotkey"},
    },
    {
        "phrase": "close tab",
        "aliases": ["close this tab", "close browser tab"],
        "type": "keyboard",
        "payload": {"keys": "ctrl+w", "mode": "hotkey"},
    },
    {
        "phrase": "screenshot",
        "aliases": ["take screenshot", "screen capture", "snip", "snipping tool"],
        "type": "keyboard",
        "payload": {"keys": "win+shift+s", "mode": "hotkey"},
    },
    {
        "phrase": "lock screen",
        "aliases": ["lock computer", "lock pc", "lock"],
        "type": "keyboard",
        "payload": {"keys": "win+l", "mode": "hotkey"},
    },
    {
        "phrase": "search",
        "aliases": ["search for", "find", "windows search"],
        "type": "keyboard",
        "payload": {"keys": "win+s", "mode": "hotkey"},
    },
    {
        "phrase": "file explorer",
        "aliases": ["open file explorer", "explorer", "my files", "open files"],
        "type": "keyboard",
        "payload": {"keys": "win+e", "mode": "hotkey"},
    },
]


def _normalize(text):
    """Lowercase, strip, collapse whitespace."""
    return " ".join(text.lower().strip().split())


def match_command(spoken_text):
    """
    Match spoken text to a registered command.
    Returns (command_dict, confidence, extracted_arg) or (None, 0, None).
    """
    text = _normalize(spoken_text)
    if not text:
        return None, 0.0, None

    best_match = None
    best_score = 0.0
    best_arg = None

    for cmd in COMMANDS:
        # Check exact phrase match
        phrases = [cmd["phrase"]] + cmd.get("aliases", [])

        for phrase in phrases:
            norm_phrase = _normalize(phrase)

            # Dynamic commands (like "open <app>") — check prefix
            if cmd.get("needs_arg"):
                if text.startswith(norm_phrase + " "):
                    arg = text[len(norm_phrase):].strip()
                    score = 0.95
                    if score > best_score:
                        best_score = score
                        best_match = cmd
                        best_arg = arg
                elif text == norm_phrase:
                    score = 0.85
                    if score > best_score:
                        best_score = score
                        best_match = cmd
                        best_arg = ""
            else:
                # Exact match
                if text == norm_phrase:
                    score = 1.0
                    if score > best_score:
                        best_score = score
                        best_match = cmd
                        best_arg = None
                else:
                    # Fuzzy match
                    ratio = difflib.SequenceMatcher(None, text, norm_phrase).ratio()
                    if ratio > 0.7 and ratio > best_score:
                        best_score = ratio
                        best_match = cmd
                        best_arg = None

    return best_match, best_score, best_arg


def build_action(command, arg=None):
    """Build an executable action dict from a matched command."""
    import copy
    action = {
        "type": command["type"],
        "description": f"Voice command: {command['phrase']}" + (f" {arg}" if arg else ""),
        "payload": copy.deepcopy(command["payload"]),
    }
    if arg and command.get("needs_arg") and command.get("arg_key"):
        action["payload"][command["arg_key"]] = arg
    return action


def get_all_phrases():
    """Return all recognized phrases for display/training."""
    phrases = []
    for cmd in COMMANDS:
        phrases.append(cmd["phrase"])
        phrases.extend(cmd.get("aliases", []))
    return phrases
