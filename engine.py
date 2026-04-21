"""
Laurence Voice Control — Main Engine
Wispr Flow talks → text arrives here → Claude plans → you confirm → it executes → breadcrumbs logged.
"""
import json
import sys
import os
import anthropic
from datetime import datetime

from config import ANTHROPIC_API_KEY, MODEL, SYSTEM_PROMPT, AUTO_EXECUTE, MAX_ACTIONS_PER_PLAN
from breadcrumbs import start_session, log_command, get_recent_context, save_learning
from executor import execute_plan


def create_client():
    key = ANTHROPIC_API_KEY or os.environ.get("ANTHROPIC_API_KEY", "")
    if not key:
        print("\n[!] ANTHROPIC_API_KEY not set.")
        print("    Set it: export ANTHROPIC_API_KEY=sk-ant-...")
        print("    Or on Windows: set ANTHROPIC_API_KEY=sk-ant-...")
        sys.exit(1)
    return anthropic.Anthropic(api_key=key)


def get_plan(client, command_text, breadcrumb_context):
    """Send command to Claude, get back a structured plan."""
    system = SYSTEM_PROMPT.replace("{breadcrumb_context}", breadcrumb_context)

    response = client.messages.create(
        model=MODEL,
        max_tokens=2000,
        system=system,
        messages=[{"role": "user", "content": command_text}],
    )

    raw = response.content[0].text

    # Try to extract JSON from the response
    try:
        # Handle markdown code blocks
        if "```json" in raw:
            raw = raw.split("```json")[1].split("```")[0]
        elif "```" in raw:
            raw = raw.split("```")[1].split("```")[0]
        plan = json.loads(raw.strip())
    except json.JSONDecodeError:
        # If Claude didn't return clean JSON, wrap the response
        plan = {
            "understanding": "Could not parse structured plan",
            "chain_of_thought": raw,
            "actions": [],
            "summary": "Plan parsing failed — Claude's raw response is in chain_of_thought",
        }

    return plan


def display_plan(plan):
    """Pretty-print the plan for user review."""
    print("\n" + "=" * 60)
    print("PLAN")
    print("=" * 60)
    print(f"  Understanding: {plan.get('understanding', '?')}")
    print(f"  Reasoning:     {plan.get('chain_of_thought', '?')[:200]}")
    print(f"  Summary:       {plan.get('summary', '?')}")
    print()

    actions = plan.get("actions", [])
    if not actions:
        print("  (no actions)")
        return

    for i, action in enumerate(actions):
        danger = " [!DANGER!]" if any(w in action.get("description", "").lower()
                                       for w in ["delete", "remove", "kill", "format", "drop"]) else ""
        print(f"  {i+1}. [{action.get('type', '?')}] {action.get('description', '?')}{danger}")

    print("=" * 60)


def confirm_execution():
    """Ask user whether to execute the plan."""
    while True:
        resp = input("\nExecute? (y)es / (n)o / (s)tep-by-step / (e)dit: ").strip().lower()
        if resp in ("y", "yes"):
            return "execute"
        elif resp in ("n", "no"):
            return "skip"
        elif resp in ("s", "step"):
            return "step"
        elif resp in ("e", "edit"):
            return "edit"
        print("  Choose: y / n / s / e")


def main():
    print()
    print("=" * 60)
    print("  LAURENCE VOICE CONTROL")
    print("  Speak via Wispr Flow -> paste/type here -> Claude plans -> you confirm -> it runs")
    print("=" * 60)
    print()
    print("Commands:  Type naturally.  'quit' to exit.  'history' to see breadcrumbs.")
    print("           'learn <key>=<value>' to save a preference.")
    print()

    client = create_client()
    session = start_session()
    print(f"  Session: {session['id']}")
    print()

    while True:
        try:
            command = input(">>> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break

        if not command:
            continue

        if command.lower() in ("quit", "exit", "q"):
            print("Session saved. Goodbye.")
            break

        if command.lower() == "history":
            ctx = get_recent_context(n_sessions=10, n_commands=30)
            print("\nRecent breadcrumbs:")
            print(ctx)
            continue

        if command.lower().startswith("learn "):
            try:
                key, value = command[6:].split("=", 1)
                save_learning(key.strip(), value.strip())
                print(f"  Saved: {key.strip()} = {value.strip()}")
            except ValueError:
                print("  Usage: learn <key>=<value>")
            continue

        # Get breadcrumb context for Claude
        breadcrumb_context = get_recent_context()

        # Plan
        print("\n  Thinking...")
        plan = get_plan(client, command, breadcrumb_context)
        display_plan(plan)

        actions = plan.get("actions", [])
        if not actions:
            log_command(session, command, plan, False, {"status": "no_actions"})
            print("  No actions to execute.")
            continue

        if len(actions) > MAX_ACTIONS_PER_PLAN:
            print(f"  [!] Plan has {len(actions)} actions (max {MAX_ACTIONS_PER_PLAN}). Truncating.")
            actions = actions[:MAX_ACTIONS_PER_PLAN]

        # Confirm
        if AUTO_EXECUTE:
            decision = "execute"
        else:
            decision = confirm_execution()

        if decision == "skip":
            log_command(session, command, plan, False, {"status": "skipped"})
            print("  Skipped.")
            continue

        if decision == "edit":
            print("  (Edit mode — re-phrase your command and try again)")
            log_command(session, command, plan, False, {"status": "edit_requested"})
            continue

        # Execute
        confirm_each = (decision == "step")
        print("\n  Executing...")
        results = execute_plan(actions, confirm_each=confirm_each)

        # Summarize
        ok = sum(1 for r in results if r.get("status") == "success")
        err = sum(1 for r in results if r.get("status") == "error")
        print(f"\n  Done: {ok} succeeded, {err} failed, {len(results) - ok - err} other")

        # Log breadcrumb
        combined_result = {
            "status": "success" if err == 0 else "partial" if ok > 0 else "failed",
            "results": results,
        }
        log_command(session, command, plan, True, combined_result)

        # Optional feedback
        feedback = input("  Feedback (or Enter to skip): ").strip()
        if feedback:
            session["commands"][-1]["feedback"] = feedback
            from breadcrumbs import _save
            _save(session)
            print("  Feedback logged.")

    print(f"\n  Session breadcrumb: {session['file']}")


if __name__ == "__main__":
    main()
