"""
TEST DRIVER — exercises the crab voice control stack end-to-end.
Run this to verify everything works without needing a microphone.
Each test "presses the plate" — triggers the action for real.

Usage:
    python test_driver.py              Run all tests
    python test_driver.py --dry        Dry run (don't execute, just match)
    python test_driver.py --pick 3 5   Run only test #3 and #5
"""
import sys
import os
import time
import json

# ─── Setup ───

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from settings_manager import settings
from voice_commands import match_command, build_action, COMMANDS, get_all_phrases
from voice_signatures import SignatureBank, extract_features
from executor import execute_action
from breadcrumbs import start_session, log_command

DRY_RUN = "--dry" in sys.argv
PICK = []
if "--pick" in sys.argv:
    idx = sys.argv.index("--pick")
    PICK = [int(x) for x in sys.argv[idx + 1:] if x.isdigit()]


def _banner(text):
    print(f"\n{'=' * 60}")
    print(f"  {text}")
    print(f"{'=' * 60}")


def _pass(msg):
    print(f"  \033[92mPASS\033[0m  {msg}")


def _fail(msg):
    print(f"  \033[91mFAIL\033[0m  {msg}")


def _info(msg):
    print(f"  \033[93mINFO\033[0m  {msg}")


def _skip(msg):
    print(f"  \033[90mSKIP\033[0m  {msg}")


results = {"pass": 0, "fail": 0, "skip": 0}


def _should_run(num):
    if PICK and num not in PICK:
        return False
    return True


# ═══════════════════════════════════════════════════════════
# TEST 1: Settings load
# ═══════════════════════════════════════════════════════════

def test_1_settings():
    _banner("TEST 1: Settings Manager")

    settings.reload()
    ini = settings.ini_path()
    if os.path.exists(ini):
        _pass(f"INI file exists: {ini}")
    else:
        _fail(f"INI file missing: {ini}")
        results["fail"] += 1
        return

    checks = [
        ("audio", "sample_rate", int),
        ("audio", "chunk_size", int),
        ("detection", "energy_threshold", int),
        ("recognition", "engine", str),
        ("latency", "ambient_calibration_ms", int),
        ("confirmation", "require_confirmation", bool),
        ("signatures", "enabled", bool),
        ("debug", "verbose", bool),
        ("debug", "dry_run", bool),
    ]
    ok = True
    for section, key, expected_type in checks:
        val = settings.get(section, key)
        if val is None:
            _fail(f"  {section}.{key} = None (missing)")
            ok = False
        elif not isinstance(val, expected_type):
            _fail(f"  {section}.{key} = {val!r} (expected {expected_type.__name__})")
            ok = False
        else:
            _info(f"  {section}.{key} = {val!r}")

    # Test write + reload round-trip
    old = settings.get("debug", "verbose")
    settings.set("debug", "verbose", True)
    settings.reload()
    if settings.get("debug", "verbose") is True:
        _pass("Settings write/reload round-trip works")
    else:
        _fail("Settings write/reload round-trip failed")
        ok = False
    settings.set("debug", "verbose", old)
    settings.reload()

    if ok:
        _pass("All settings loaded and typed correctly")
        results["pass"] += 1
    else:
        results["fail"] += 1


# ═══════════════════════════════════════════════════════════
# TEST 2: Command matching
# ═══════════════════════════════════════════════════════════

def test_2_command_matching():
    _banner("TEST 2: Command Matching")

    test_phrases = [
        # (input, expected_phrase, expect_arg)
        ("change window", "change window", None),
        ("switch window", "change window", None),    # alias
        ("alt tab", "change window", None),           # alias
        ("task manager", "task manager", None),
        ("open task manager", "task manager", None),  # alias
        ("press start", "press start", None),
        ("select all", "select all", None),
        ("copy to clipboard", "copy to clipboard", None),
        ("copy", "copy to clipboard", None),          # alias
        ("paste", "paste from clipboard", None),      # alias
        ("open advanced clipboard", "open advanced clipboard", None),
        ("clipboard history", "open advanced clipboard", None),  # alias
        ("show the time", "show the time", None),
        ("open settings", "open settings", None),
        ("take me to gmail", "take me to gmail", None),
        ("take me to calendar", "take me to calendar", None),
        ("screenshot", "screenshot", None),
        ("lock screen", "lock screen", None),
        ("open telegram", "open telegram", None),
        ("open notepad", "open", "notepad"),           # dynamic
        ("open chrome", "open", "chrome"),             # dynamic
        ("close spotify", "close", "spotify"),         # dynamic
        ("spell check", "spell check", None),
        ("save", "save", None),
        ("undo", "undo", None),
        ("redo", "redo", None),
        ("new tab", "new tab", None),
        ("close tab", "close tab", None),
        ("file explorer", "file explorer", None),
        ("minimize all", "minimize all", None),
    ]

    ok = True
    for spoken, expected_phrase, expected_arg in test_phrases:
        cmd, score, arg = match_command(spoken)
        if cmd is None:
            _fail(f'  "{spoken}" -> NO MATCH (expected "{expected_phrase}")')
            ok = False
        elif cmd["phrase"] != expected_phrase:
            _fail(f'  "{spoken}" -> "{cmd["phrase"]}" (expected "{expected_phrase}")')
            ok = False
        elif expected_arg is not None and arg != expected_arg:
            _fail(f'  "{spoken}" -> arg="{arg}" (expected "{expected_arg}")')
            ok = False
        else:
            _pass(f'  "{spoken}" -> "{cmd["phrase"]}" (score={score:.2f})'
                  + (f' arg="{arg}"' if arg else ""))

    # Test fuzzy matching — slight misspellings
    fuzzy_tests = [
        ("chagne window", "change window"),    # typo
        ("taks manager", "task manager"),       # typo
        ("selet all", "select all"),            # typo
    ]
    for spoken, expected in fuzzy_tests:
        cmd, score, _ = match_command(spoken)
        if cmd and cmd["phrase"] == expected and score > 0.6:
            _pass(f'  FUZZY "{spoken}" -> "{cmd["phrase"]}" (score={score:.2f})')
        else:
            _info(f'  FUZZY "{spoken}" -> {"no match" if not cmd else cmd["phrase"]} '
                  f'(score={score:.2f}) — acceptable, not critical')

    # Test garbage input
    cmd, score, _ = match_command("xyzzy blorp fnargle")
    if cmd is None or score < 0.5:
        _pass(f'  Garbage input rejected (score={score:.2f})')
    else:
        _fail(f'  Garbage input matched: "{cmd["phrase"]}" (score={score:.2f})')
        ok = False

    if ok:
        results["pass"] += 1
    else:
        results["fail"] += 1


# ═══════════════════════════════════════════════════════════
# TEST 3: Action building
# ═══════════════════════════════════════════════════════════

def test_3_action_building():
    _banner("TEST 3: Action Building")

    ok = True
    for cmd in COMMANDS:
        try:
            action = build_action(cmd, "test_arg" if cmd.get("needs_arg") else None)
            if "type" not in action or "payload" not in action:
                _fail(f'  "{cmd["phrase"]}" -> missing type or payload')
                ok = False
            else:
                _pass(f'  "{cmd["phrase"]}" -> [{action["type"]}]')
        except Exception as e:
            _fail(f'  "{cmd["phrase"]}" -> ERROR: {e}')
            ok = False

    if ok:
        results["pass"] += 1
    else:
        results["fail"] += 1


# ═══════════════════════════════════════════════════════════
# TEST 4: Executor (LIVE — actually runs commands)
# ═══════════════════════════════════════════════════════════

def test_4_executor():
    _banner("TEST 4: Executor (LIVE)" + (" [DRY RUN]" if DRY_RUN else ""))

    safe_commands = [
        ("show the time", None, "Should print current time"),
        ("press start", None, "Opens start menu — press again to close"),
    ]

    ok = True
    for phrase, arg, description in safe_commands:
        cmd, score, matched_arg = match_command(phrase)
        if not cmd:
            _fail(f'  Could not match "{phrase}"')
            ok = False
            continue

        action = build_action(cmd, arg or matched_arg)
        _info(f'  Executing: {description}')
        _info(f'    [{action["type"]}] {action.get("payload", {})}')

        if DRY_RUN:
            _skip(f'  "{phrase}" — dry run, skipping execution')
            continue

        result = execute_action(action)
        status = result.get("status", "unknown")
        msg = result.get("message", "")[:120]

        if status == "success":
            _pass(f'  "{phrase}" -> {msg}')
        else:
            _fail(f'  "{phrase}" -> [{status}] {msg}')
            ok = False

        time.sleep(1.5)  # pause between actions so you can see them

    if DRY_RUN:
        results["skip"] += 1
    elif ok:
        results["pass"] += 1
    else:
        results["fail"] += 1


# ═══════════════════════════════════════════════════════════
# TEST 5: Breadcrumbs
# ═══════════════════════════════════════════════════════════

def test_5_breadcrumbs():
    _banner("TEST 5: Breadcrumbs")

    session = start_session()
    if not os.path.exists(session["file"]):
        _fail(f"Session file not created: {session['file']}")
        results["fail"] += 1
        return

    _pass(f"Session started: {session['id']}")

    # Log a test command
    plan = {
        "understanding": "test command",
        "chain_of_thought": "test driver",
        "actions": [{"type": "test", "description": "test", "payload": {}}],
        "summary": "test",
    }
    log_command(session, "test_driver_ping", plan, True, {"status": "success"})

    # Verify it was saved
    with open(session["file"], "r") as f:
        data = json.load(f)

    if len(data.get("commands", [])) == 1:
        _pass("Command logged successfully")
        results["pass"] += 1
    else:
        _fail(f"Expected 1 command, got {len(data.get('commands', []))}")
        results["fail"] += 1

    # Clean up test session file
    os.remove(session["file"])
    _info("Cleaned up test session file")


# ═══════════════════════════════════════════════════════════
# TEST 6: Voice signatures (feature extraction only, no mic)
# ═══════════════════════════════════════════════════════════

def test_6_signatures():
    _banner("TEST 6: Voice Signature System")

    import struct
    import math

    # Generate a synthetic WAV — 0.5s sine wave at 440Hz
    rate = 16000
    duration = 0.5
    n_samples = int(rate * duration)
    samples = [int(16000 * math.sin(2 * math.pi * 440 * t / rate)) for t in range(n_samples)]
    raw = struct.pack(f"<{n_samples}h", *samples)

    import io, wave
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(raw)
    wav_data = buf.getvalue()

    # Test feature extraction
    features = extract_features(wav_data)
    if features["energy"] and features["zcr"] and features["duration"] > 0:
        _pass(f"Feature extraction OK: {len(features['energy'])} energy frames, "
              f"duration={features['duration']:.2f}s")
    else:
        _fail(f"Feature extraction failed: {features}")
        results["fail"] += 1
        return

    # Test signature bank
    bank = SignatureBank()
    ok = bank.record_signature("__test__", wav_data)
    if ok:
        _pass("Signature recording OK")
    else:
        _fail("Signature recording failed")
        results["fail"] += 1
        return

    # Test matching against itself
    matched_phrase, score = bank.match(wav_data, threshold=0.3)
    if matched_phrase == "__test__" and score > 0.5:
        _pass(f"Self-match OK: score={score:.2f}")
    else:
        _fail(f"Self-match failed: phrase={matched_phrase}, score={score:.2f}")
        results["fail"] += 1
        return

    # Clean up test signature files
    import glob
    for f in glob.glob(os.path.join(os.path.dirname(__file__), "voice_signatures", "sig___test__*")):
        os.remove(f)
    _info("Cleaned up test signature files")

    results["pass"] += 1


# ═══════════════════════════════════════════════════════════
# TEST 7: PyAudio device check
# ═══════════════════════════════════════════════════════════

def test_7_audio_device():
    _banner("TEST 7: Audio Devices")

    try:
        import pyaudio
        pa = pyaudio.PyAudio()
        count = pa.get_device_count()
        _pass(f"PyAudio OK: {count} device(s) found")

        default_in = pa.get_default_input_device_info()
        _pass(f"Default mic: {default_in['name']} (index {default_in['index']})")
        _info(f"  Max channels: {int(default_in['maxInputChannels'])}")
        _info(f"  Default rate: {int(default_in['defaultSampleRate'])} Hz")

        # List all input devices
        _info("  All input devices:")
        for i in range(count):
            info = pa.get_device_info_by_index(i)
            if info["maxInputChannels"] > 0:
                _info(f"    [{i}] {info['name']} "
                      f"(ch={int(info['maxInputChannels'])}, "
                      f"rate={int(info['defaultSampleRate'])})")

        # Try opening a stream briefly
        try:
            stream = pa.open(
                format=pyaudio.paInt16,
                channels=1,
                rate=settings.sample_rate,
                input=True,
                input_device_index=settings.device_index,
                frames_per_buffer=settings.chunk_size,
            )
            data = stream.read(settings.chunk_size, exception_on_overflow=False)
            stream.stop_stream()
            stream.close()

            from voice_listener import _rms
            rms = _rms(data, 2)
            _pass(f"Stream opened OK: chunk={len(data)} bytes, RMS={rms:.0f}")
        except Exception as e:
            _fail(f"Stream open failed: {e}")
            results["fail"] += 1
            pa.terminate()
            return

        pa.terminate()
        results["pass"] += 1

    except ImportError:
        _fail("PyAudio not installed")
        results["fail"] += 1
    except Exception as e:
        _fail(f"Audio device error: {e}")
        results["fail"] += 1


# ═══════════════════════════════════════════════════════════
# MAIN
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    _banner("CRAB VOICE CONTROL — TEST DRIVER")
    print(f"  Mode: {'DRY RUN' if DRY_RUN else 'LIVE (commands will execute!)'}")
    if PICK:
        print(f"  Running only tests: {PICK}")
    print(f"  Settings: {settings.ini_path()}")
    print()

    tests = [
        (1, test_1_settings),
        (2, test_2_command_matching),
        (3, test_3_action_building),
        (4, test_4_executor),
        (5, test_5_breadcrumbs),
        (6, test_6_signatures),
        (7, test_7_audio_device),
    ]

    for num, fn in tests:
        if _should_run(num):
            try:
                fn()
            except Exception as e:
                _fail(f"  TEST {num} CRASHED: {e}")
                import traceback
                traceback.print_exc()
                results["fail"] += 1

    _banner("RESULTS")
    total = results["pass"] + results["fail"] + results["skip"]
    print(f"  \033[92m{results['pass']} passed\033[0m  "
          f"\033[91m{results['fail']} failed\033[0m  "
          f"\033[90m{results['skip']} skipped\033[0m  "
          f"/ {total} total")
    print()

    if results["fail"] > 0:
        sys.exit(1)
