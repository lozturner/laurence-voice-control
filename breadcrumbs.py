"""
Breadcrumb system — logs every session so we learn over time.
Each session gets a timestamped JSON file.
The system loads recent breadcrumbs to give Claude context about past commands.
"""
import json
import os
import glob
from datetime import datetime
from config import BREADCRUMBS_DIR, LEARNED_DIR


def start_session():
    """Create a new session breadcrumb file, return session dict."""
    session_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    session = {
        "id": session_id,
        "started": datetime.now().isoformat(),
        "commands": [],
        "file": os.path.join(BREADCRUMBS_DIR, f"session_{session_id}.json"),
    }
    _save(session)
    return session


def log_command(session, command_text, plan, executed, result, feedback=None):
    """Log a single command cycle to the session."""
    entry = {
        "timestamp": datetime.now().isoformat(),
        "command": command_text,
        "plan": plan,
        "executed": executed,
        "result": result,
        "feedback": feedback,
    }
    session["commands"].append(entry)
    _save(session)
    return entry


def get_recent_context(n_sessions=5, n_commands=20):
    """Load recent breadcrumbs to inject into Claude's system prompt."""
    files = sorted(glob.glob(os.path.join(BREADCRUMBS_DIR, "session_*.json")), reverse=True)
    context_lines = []
    command_count = 0

    for f in files[:n_sessions]:
        try:
            with open(f, "r") as fh:
                data = json.load(fh)
            for cmd in reversed(data.get("commands", [])):
                if command_count >= n_commands:
                    break
                line = f"- [{cmd.get('timestamp', '?')}] \"{cmd['command']}\" → {cmd.get('result', {}).get('status', '?')}"
                if cmd.get("feedback"):
                    line += f" (feedback: {cmd['feedback']})"
                context_lines.append(line)
                command_count += 1
        except (json.JSONDecodeError, KeyError):
            continue
        if command_count >= n_commands:
            break

    if not context_lines:
        return "No previous sessions found. This is a fresh start."
    return "\n".join(reversed(context_lines))


def save_learning(key, value):
    """Save a learned preference or pattern for future use."""
    learn_file = os.path.join(LEARNED_DIR, "preferences.json")
    data = {}
    if os.path.exists(learn_file):
        with open(learn_file, "r") as f:
            data = json.load(f)
    data[key] = {"value": value, "updated": datetime.now().isoformat()}
    with open(learn_file, "w") as f:
        json.dump(data, f, indent=2)


def load_learnings():
    """Load all learned preferences."""
    learn_file = os.path.join(LEARNED_DIR, "preferences.json")
    if os.path.exists(learn_file):
        with open(learn_file, "r") as f:
            return json.load(f)
    return {}


def _save(session):
    with open(session["file"], "w") as f:
        json.dump(session, f, indent=2, default=str)
