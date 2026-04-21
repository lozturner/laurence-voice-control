"""
Action executor — takes a plan's actions and runs them on Windows 10.
Each action type has its own handler.
"""
import subprocess
import os
import sys
import json
import time
import pyautogui
import pygetwindow as gw


def execute_action(action):
    """Execute a single action, return result dict."""
    action_type = action.get("type", "")
    payload = action.get("payload", {})
    desc = action.get("description", "")

    try:
        handler = HANDLERS.get(action_type)
        if not handler:
            return {"status": "error", "message": f"Unknown action type: {action_type}"}
        result = handler(payload)
        result["action_description"] = desc
        return result
    except Exception as e:
        return {"status": "error", "message": str(e), "action_description": desc}


def execute_plan(actions, confirm_each=False):
    """Execute all actions in a plan. Returns list of results."""
    results = []
    for i, action in enumerate(actions):
        print(f"  [{i+1}/{len(actions)}] {action.get('description', '?')}")

        if confirm_each:
            resp = input("    Execute this step? (y/n/stop): ").strip().lower()
            if resp == "stop":
                results.append({"status": "stopped", "message": "User stopped execution"})
                break
            elif resp != "y":
                results.append({"status": "skipped", "message": "User skipped"})
                continue

        result = execute_action(action)
        status_icon = "OK" if result["status"] == "success" else "ERR"
        print(f"    -> [{status_icon}] {result.get('message', '')[:120]}")
        results.append(result)

        if result["status"] == "error":
            print(f"    Action failed. Continuing...")

    return results


# --- Action handlers ---

def _shell(payload):
    cmd = payload["command"]
    result = subprocess.run(
        cmd, shell=True, capture_output=True, text=True, timeout=30,
        cwd=os.path.expanduser("~")
    )
    output = result.stdout.strip() or result.stderr.strip()
    return {
        "status": "success" if result.returncode == 0 else "error",
        "message": output[:500] if output else f"Exit code: {result.returncode}",
        "returncode": result.returncode,
    }


def _python(payload):
    code = payload["code"]
    # Execute in a subprocess for safety
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True, text=True, timeout=30
    )
    output = result.stdout.strip() or result.stderr.strip()
    return {
        "status": "success" if result.returncode == 0 else "error",
        "message": output[:500] if output else "Executed successfully",
    }


def _file_write(payload):
    path = os.path.expanduser(payload["path"])
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(payload["content"])
    return {"status": "success", "message": f"Wrote {len(payload['content'])} chars to {path}"}


def _file_read(payload):
    path = os.path.expanduser(payload["path"])
    with open(path, "r", encoding="utf-8") as f:
        content = f.read()
    preview = content[:300] + ("..." if len(content) > 300 else "")
    return {"status": "success", "message": preview}


def _app_launch(payload):
    name = payload["name"]
    # Try common patterns
    result = subprocess.Popen(
        f'start "" "{name}"', shell=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    time.sleep(1)
    return {"status": "success", "message": f"Launched: {name}"}


def _window(payload):
    action = payload["action"]
    title = payload.get("title", "")

    windows = gw.getWindowsWithTitle(title)
    if not windows:
        return {"status": "error", "message": f"No window found matching: {title}"}

    win = windows[0]
    if action == "focus":
        win.activate()
    elif action == "minimize":
        win.minimize()
    elif action == "maximize":
        win.maximize()
    elif action == "close":
        win.close()
    else:
        return {"status": "error", "message": f"Unknown window action: {action}"}

    return {"status": "success", "message": f"Window '{win.title}': {action}"}


def _keyboard(payload):
    keys = payload["keys"]
    mode = payload.get("mode", "hotkey")

    if mode == "hotkey":
        pyautogui.hotkey(*keys.split("+"))
    elif mode == "type":
        pyautogui.typewrite(keys, interval=0.02)
    else:
        return {"status": "error", "message": f"Unknown keyboard mode: {mode}"}

    return {"status": "success", "message": f"Keyboard {mode}: {keys}"}


def _mouse(payload):
    action = payload.get("action", "click")
    x = payload.get("x", None)
    y = payload.get("y", None)

    if action == "click":
        button = payload.get("button", "left")
        if x is not None and y is not None:
            pyautogui.click(x, y, button=button)
        else:
            pyautogui.click(button=button)
    elif action == "move":
        pyautogui.moveTo(x, y)
    elif action == "scroll":
        amount = payload.get("amount", 3)
        pyautogui.scroll(amount)
    else:
        return {"status": "error", "message": f"Unknown mouse action: {action}"}

    return {"status": "success", "message": f"Mouse {action} at ({x}, {y})"}


def _clipboard(payload):
    import pyperclip
    action = payload.get("action", "copy")

    if action == "set":
        pyperclip.copy(payload.get("text", ""))
        return {"status": "success", "message": "Text copied to clipboard"}
    elif action == "paste":
        pyautogui.hotkey("ctrl", "v")
        return {"status": "success", "message": "Pasted from clipboard"}
    elif action == "copy":
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.2)
        text = pyperclip.paste()
        return {"status": "success", "message": f"Copied: {text[:100]}"}

    return {"status": "error", "message": f"Unknown clipboard action: {action}"}


def _agent(payload):
    """Placeholder for sub-agent calls — will be expanded."""
    return {
        "status": "success",
        "message": f"Agent task queued: {payload.get('task', 'unknown')}",
        "needs_followup": True,
    }


HANDLERS = {
    "shell": _shell,
    "python": _python,
    "file_write": _file_write,
    "file_read": _file_read,
    "app_launch": _app_launch,
    "window": _window,
    "keyboard": _keyboard,
    "mouse": _mouse,
    "clipboard": _clipboard,
    "agent": _agent,
}
