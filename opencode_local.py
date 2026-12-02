"""Access the dashboard user's OpenCode CLI and model preferences."""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path


def _command():
    executable = shutil.which(os.getenv("JAFAR_OPENCODE_BIN") or "opencode")
    if not executable and not os.getenv("JAFAR_OPENCODE_BIN"):
        executable = shutil.which(str(Path.home() / ".opencode/bin/opencode"))
    if not executable:
        raise ValueError("OpenCode was not found. Start JAFAR from your OpenCode shell or set JAFAR_OPENCODE_BIN.")
    return executable


def _invoke(arguments, *, prompt=None, env=None, timeout=45):
    directory = Path(os.getenv("JAFAR_OPENCODE_DIR") or Path(__file__).parent).expanduser()
    if not directory.is_dir():
        raise ValueError("JAFAR_OPENCODE_DIR must point to your local OpenCode project directory.")
    try:
        return subprocess.run([_command(), *arguments], cwd=directory, env=env,
                              input=prompt or "", text=True, encoding="utf-8", errors="replace",
                              capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise ValueError("OpenCode timed out. Check the provider in your local OpenCode terminal.") from None


def _failure(output):
    # Match diagnostics locally. CLI output can contain provider secrets and request bodies.
    diagnostic = (output.stdout + output.stderr).lower()
    if any(word in diagnostic for word in ("401", "403", "unauthorized", "api key", "authentication", "credential")):
        return "OpenCode could not authenticate. Use /connect in local OpenCode, then refresh models."
    if any(word in diagnostic for word in ("429", "quota", "rate limit", "insufficient balance")):
        return "The OpenCode provider reached a usage limit. Pick another model or check your provider account."
    if "model" in diagnostic and any(word in diagnostic for word in ("not found", "notfound", "unknown", "unavailable")):
        return "OpenCode could not use this model. Refresh models and choose one available to your account."
    return "OpenCode failed. Check the model in local OpenCode and run JAFAR under the same user and project directory."


def model_catalog():
    output = _invoke(["models"])
    if output.returncode:
        raise ValueError(_failure(output))
    models = sorted({line.strip() for line in output.stdout.splitlines()
                     if re.fullmatch(r"[\w.-]+/[\w.:/@+-]+", line.strip())})
    state = Path(os.getenv("XDG_STATE_HOME") or Path.home() / ".local/state")
    recent = []
    try:
        prefs = json.loads((state / "opencode/model.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prefs = {}
    entries = prefs.get("recent") if isinstance(prefs, dict) else None
    available = set(models)
    for item in entries if isinstance(entries, list) else []:
        if isinstance(item, dict):
            model = f"{item.get('providerID')}/{item.get('modelID')}"
            if model in available and model not in recent:
                recent.append(model)
    return {"models": models, "recent": recent}


def reply(messages, model):
    try:
        config = json.loads(os.getenv("OPENCODE_CONFIG_CONTENT") or "{}")
        config["share"] = "disabled"
        config.setdefault("agent", {})["jafar-analyst"] = {
            "mode": "primary", "description": "JAFAR evidence analyst", "permission": {"*": "deny"}}
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Check the local OPENCODE_CONFIG_CONTENT configuration.") from None
    env = {**os.environ, "OPENCODE_CONFIG_CONTENT": json.dumps(config)}
    args = ["run", "--format", "json", "--agent", "jafar-analyst"]
    if model:
        args.extend(["--model", model])
    output = _invoke(args, prompt=json.dumps(messages), env=env, timeout=150)
    if output.returncode:
        raise ValueError(_failure(output))
    for line in output.stdout.splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            raise ValueError("Unexpected OpenCode output. Check that the CLI supports run --format json.") from None
        if event.get("type") == "error":
            raise ValueError(_failure(output))
        if event.get("type") == "text":
            yield event["part"]["text"]
