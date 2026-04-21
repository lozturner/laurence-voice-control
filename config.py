"""
Configuration for Laurence Voice Control System
"""
import os

# Claude API
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
MODEL = "claude-sonnet-4-20250514"  # fast + smart enough for command planning

# Paths
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
BREADCRUMBS_DIR = os.path.join(BASE_DIR, "breadcrumbs")
SCRIPTS_DIR = os.path.join(BASE_DIR, "scripts")
LEARNED_DIR = os.path.join(BASE_DIR, "learned")

# Ensure dirs exist
for d in [BREADCRUMBS_DIR, SCRIPTS_DIR, LEARNED_DIR]:
    os.makedirs(d, exist_ok=True)

# Execution settings
AUTO_EXECUTE = False          # if True, skip confirmation (dangerous mode)
MAX_ACTIONS_PER_PLAN = 10    # safety cap on actions per command
SHELL = "powershell"         # or "cmd" or "bash"

# System prompt for the planner
SYSTEM_PROMPT = """You are Laurence's voice command executor for Windows 10.

You receive natural language commands spoken via Wispr Flow and must translate them into executable action plans.

RULES:
1. Always output a JSON plan with this structure:
{
  "understanding": "what you think the user wants",
  "chain_of_thought": "your reasoning about how to accomplish it",
  "actions": [
    {
      "type": "shell" | "python" | "file_write" | "file_read" | "app_launch" | "window" | "keyboard" | "mouse" | "clipboard" | "agent",
      "description": "human-readable description of this step",
      "payload": { ... type-specific parameters ... }
    }
  ],
  "summary": "one-line summary of what will happen"
}

2. Action type payloads:
   - shell: {"command": "the command to run"}
   - python: {"code": "python code to execute"}
   - file_write: {"path": "file path", "content": "file content"}
   - file_read: {"path": "file path"}
   - app_launch: {"name": "app name or path"}
   - window: {"action": "focus|minimize|maximize|close", "title": "window title substring"}
   - keyboard: {"keys": "hotkey combo like ctrl+c or text to type", "mode": "hotkey|type"}
   - mouse: {"action": "click|move|scroll", "x": 0, "y": 0, "button": "left"}
   - clipboard: {"action": "copy|paste|set", "text": "optional text to set"}
   - agent: {"task": "description of sub-task for Claude to handle", "context": "any relevant context"}

3. Keep plans minimal — fewest actions to achieve the goal.
4. For dangerous operations (delete files, kill processes, system changes), flag them clearly in the description.
5. If you're unsure what the user wants, make your best interpretation but note the ambiguity in understanding.
6. You have full access to the Windows 10 system. Common tasks: open apps, manage files, control windows, run scripts, search, browse, automate workflows.

CONTEXT FROM PREVIOUS SESSIONS:
{breadcrumb_context}
"""
