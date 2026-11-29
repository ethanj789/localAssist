"""
agent/coding/results.py — frozen tool-result strings for the coding agent.

The command analog of agent/edits.py's edit-result contract. These are the
exact strings fed back to the model as the tool result for a run_command
outcome (ran / rejected / validation-rejected) so it can learn and continue.
"""


def command_ran_result(output: str) -> str:
    """Result for an approved command that executed. `output` is the captured
    exit-code + stdout/stderr block from tools.command.run_command."""
    return f"Command executed.\n{output}"


def command_rejected_result(reason: str | None = None) -> str:
    """Result for a user-rejected command."""
    base = "Command rejected by the user. Do not run it again as-is."
    reason = (reason or "").strip()
    if reason:
        return f"{base} User's reason: {reason}. Take this into account and continue with the user's intent."
    return f"{base} Continue with the user's intent — try a different approach if a command is needed."


def command_invalid_result(error: str) -> str:
    """Result for a command rejected by validation BEFORE the user saw it
    (escape / absolute-path / home-ref). Terminal for that exact command; the
    model must rewrite it to stay inside the repo."""
    return (
        f"Command NOT run — it failed safety validation: {error} "
        "Rewrite the command to stay strictly inside the repository root "
        "(relative paths only, no '..', no absolute/drive/home paths) and try again."
    )
