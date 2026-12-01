"""Console entry point for the Dungeondraft MCP server and installer."""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import textwrap
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from . import (
    __version__,
    client_config,
    companion_update,
    installer,
    preflight,
    server,
    state_paths,
    update_staging,
    updates,
)


def build_parser() -> argparse.ArgumentParser:
    """Build the command parser for opt-in local installation actions."""
    # The raw formatter keeps the version text's line break.
    parser = argparse.ArgumentParser(
        prog="battlemap-mcp", formatter_class=argparse.RawDescriptionHelpFormatter
    )
    version = f"%(prog)s {__version__}\n{updates.OFFICIAL_PROJECT}"
    parser.add_argument("--version", action="version", version=version)
    commands = parser.add_subparsers(dest="command")
    setup = commands.add_parser("setup", help="install client skills and register this launcher")
    setup.add_argument("--client", required=True, choices=("codex", "claude-code", "opencode"))
    setup.add_argument("--server-executable", type=Path, help="durable MCP server launcher")
    for flag in ("--dry-run", "--force", "--yes"):
        setup.add_argument(flag, action="store_true")

    install = commands.add_parser(
        "install", help="install the Dungeondraft bridge and optional skills"
    )
    install.add_argument("--mods-dir", type=Path)
    install.add_argument("--server-executable", type=Path, help="durable MCP server launcher")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--force", action="store_true")
    install.add_argument(
        "--move-other-copies",
        action="store_true",
        help="back up other Battlemap MCP Bridge copies in the mods folder, outside it",
    )
    install.add_argument("--yes", action="store_true")
    install.add_argument("--client", choices=("claude-code", "codex", "none"), default="none")

    doctor = commands.add_parser("doctor", help="check the installed bridge")
    doctor.add_argument("--mods-dir", type=Path)
    doctor.add_argument("--brief", action="store_true", help="show a simple connection result")
    doctor.add_argument(
        "--live", action="store_true", help="authenticate and compare the running bridge"
    )

    update = commands.add_parser(
        "update", help="download, verify and set up the latest release beside this one"
    )
    update.add_argument("--yes", action="store_true", help="stage without asking")
    update.add_argument(
        "--install-bridge",
        action="store_true",
        help="also install the new release's Dungeondraft mod, when it can go in now",
    )

    uninstall = commands.add_parser("uninstall", help="remove the installed bridge")
    uninstall.add_argument("--mods-dir", required=True, type=Path)
    uninstall.add_argument("--yes", action="store_true")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the stdio MCP server when invoked without a subcommand.

    A real start (no `argv`) of a frozen companion may hand over to a staged
    update (`_hand_over`).
    """
    arguments = list(sys.argv[1:] if argv is None else argv)
    if argv is None:
        handed = _hand_over(arguments)
        if handed is not None:
            return handed
        # Running from versions/<v>/: keep a later update from removing it.
        update_staging.hold_in_use()
    if not arguments:
        server.main()
        return 0
    return dispatch_installer(build_parser().parse_args(arguments))


def _hand_over(arguments: list[str]) -> int | None:
    """Run a staged update instead of this copy, or None to run this copy.

    Only the MCP server start, which is what clients are registered to run
    (no arguments), counts attempts and later confirms
    (`update_staging.resolve_launch`). A command line runs in a staged version
    only once a chat has confirmed it (`peek_launch`), and otherwise here.

    Nothing here may stop the registered version from starting: any failure
    to read the pointer or to start the staged copy runs this one. Only
    stderr is written, since stdout is the MCP wire.
    """
    if not getattr(sys, "frozen", False):
        return None
    try:
        if arguments:
            launch = update_staging.peek_launch()
        else:
            launch = update_staging.resolve_launch()
    except Exception as error:  # noqa: BLE001 - this copy must still start
        print(f"battlemap-mcp: staged update skipped ({error!r})", file=sys.stderr)
        return None
    if launch.target is None:
        if arguments and launch.reason == "pending":
            print(
                "battlemap-mcp: an update is staged and starts with your next chat; "
                "this command runs in the installed version.",
                file=sys.stderr,
            )
        return None
    try:
        return update_staging.hand_over(launch.target, arguments)
    except Exception as error:  # noqa: BLE001 - this copy must still start
        print(f"battlemap-mcp: could not start {launch.target} ({error!r})", file=sys.stderr)
        return None


def dispatch_installer(args: argparse.Namespace) -> int:
    """Run an explicitly selected installer command after showing its plan."""
    if args.command == "setup":
        return _setup(args)
    if args.command == "update":
        return _update(args)
    state_dir = installer.default_state_dir()
    if args.command == "doctor":
        print(updates.OFFICIAL_PROJECT)
        report = installer.doctor(
            args.mods_dir or installer.default_mods_dir(), state_dir=state_dir
        )
        if args.brief:
            code = _brief_doctor(report, live=args.live)
            _report_update()
            return code
        print(f"static files: {report.status}: {report.destination}")
        print(report.recommended_action)
        evidence = installer.latest_log_evidence(installer.dungeondraft_data_dir())
        print(f"latest log (historical; not correlated with live ping): {evidence.status}")
        if evidence.path is not None:
            print(f"  log: {evidence.path}")
        print(f"  mod path: {evidence.mod_path!r}; protocol: {evidence.protocol}")
        if len(evidence.mod_paths) > 1:
            print(
                "  Multiple bridge copies discovered; log order does not identify the loaded copy."
            )
            for candidate in evidence.mod_paths:
                print(f"  candidate: {candidate}")
        live_ok = True
        if args.live:
            identity = installer.live_bridge_identity()
            print(f"live identity: {identity.status}: {identity.detail}")
            print(f"  loaded mod root: {identity.bridge_root!r}")
            print(f"  process ID: {identity.process_id}; source SHA-256: {identity.bridge_sha256}")
            if identity.status == "untrusted":
                print("  A bridge is answering, but it does not share this companion's token.")
            elif identity.status == "unavailable":
                print(
                    "  Start Dungeondraft, enable Battlemap MCP Bridge, then open or create a map."
                )
                print("  Wait for loading to finish and close any dialogs before checking again.")
            elif identity.bridge_root is None:
                print(
                    "  Loaded path unavailable; update the bridge to report its runtime location."
                )
            live_ok = identity.status == "current"
        else:
            print("live identity: not checked (use --live)")
        for label, path in client_config.claude_registry_paths().items():
            print(f"{label}: {client_config.inspect_registration(path)} [{path}]")
        for label, destination in (
            ("Codex", installer.codex_skills_dir()),
            ("Claude Code", installer.claude_code_skills_dir()),
        ):
            print(f"{label} skills: {destination}")
            for name, status in installer.inspect_skills(destination).items():
                print(f"  {name}: {status}")
        _report_update()
        return 0 if report.status == "healthy" and live_ok else 1

    if args.command == "uninstall":
        print(f"remove bridge: {args.mods_dir / 'battlemap-mcp-bridge'}")
        if not _confirm(args.yes):
            return 2
        try:
            result = installer.uninstall(args.mods_dir, state_dir=state_dir)
        except installer.InstallConflictError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if not result.changed:
            print("Bridge was not removed because it is unknown or modified.", file=sys.stderr)
            return 1
        print(f"uninstalled: {result.destination}")
        return 0

    if args.command != "install":
        return 2

    executable = _launcher(args.server_executable)
    if args.client != "none":
        try:
            client_config.validate_launcher(executable)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    now = datetime.now(UTC)
    mods_dir = args.mods_dir or installer.default_mods_dir()
    plan = installer.plan_install(mods_dir, now, state_dir=state_dir)
    client_label = "Codex" if args.client == "codex" else "Claude Code"
    skills_dir = (
        installer.codex_skills_dir()
        if args.client == "codex"
        else installer.claude_code_skills_dir()
    )
    skills_plan = (
        installer.plan_codex_skills_install(skills_dir, now)
        if args.client in {"codex", "claude-code"}
        else None
    )
    for action in plan.actions:
        print(action)
    for original, backup in installer.other_copy_backups(plan):
        verb = "move" if args.move_other_copies else "with --move-other-copies, move"
        print(f"{verb} {original} to {backup}")
    print(f"destination: {plan.destination}")
    print(f"runtime state: {state_paths.state_dir()}")
    configured = installer.configured_mods_dir(installer.dungeondraft_data_dir() / "config.ini")
    if configured is not None and configured.resolve() != mods_dir.resolve():
        print(
            f"Warning: Dungeondraft loads mods from {configured}, not {mods_dir}. "
            "Select the intended directory in Dungeondraft before using this install."
        )
    if skills_plan is not None:
        print(f"install {client_label} skills: {skills_plan.destination}")
    access = preflight.directory_write_access(plan.destination)
    print(f"destination write access: {access}")
    if access == "denied":
        print(
            f"Write access was denied for {plan.destination}. Choose a writable mods directory "
            "in Dungeondraft settings, then rerun install.",
            file=sys.stderr,
        )
        return 1
    if access == "unknown":
        print("Write access could not be verified without modifying files; installation may fail.")
    if args.dry_run:
        return 0

    if not _confirm(args.yes):
        return 2

    try:
        result = installer.apply_install(
            plan, force=args.force, move_other_copies=args.move_other_copies
        )
    except installer.InstallConflictError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except PermissionError:
        print(
            f"Write access was denied for {plan.destination}. "
            "Choose a writable mods directory in Dungeondraft settings, then rerun install. "
            "Dungeondraft must be configured to load the selected directory.",
            file=sys.stderr,
        )
        return 1

    print(f"installed: {result.destination}")
    for original, backup in result.moved_copies:
        print(f"moved: {original} -> {backup}")
    if skills_plan is not None:
        try:
            skills = installer.apply_codex_skills_install(skills_plan, force=args.force)
        except installer.InstallConflictError as exc:
            print(
                f"Bridge was installed, but {client_label} skills were not updated: {exc}",
                file=sys.stderr,
            )
            return 1
        except PermissionError:
            print(
                f"Bridge was installed, but write access was denied for {client_label} skills at "
                f"{skills_plan.destination}.",
                file=sys.stderr,
            )
            return 1
        _report_skills(client_label, skills, executable, args.client)
    registration = client_config.register_client(
        args.client,
        executable,
    )
    if registration.manual_command is not None:
        client_label = "Codex" if args.client == "codex" else "Claude Code"
        if registration.existing_command is not None:
            print(f"{client_label} CLI registration failed.")
            _explain_existing_registration(registration.existing_command, "install")
            return 1
        if registration.client_cli_available:
            print(f"{client_label} CLI registration failed. Run:")
        else:
            installed_content = f"bridge and {client_label} skills"
            print(f"{client_label} CLI was not available; {installed_content} installed. Run:")
        print(_display_command(registration.manual_command))
        return 1
    return 0


def _stdin_is_terminal() -> bool:
    """Whether a person can answer on stdin.

    Windows reports isatty() true for the NUL device, so stdin=DEVNULL passed
    for a console; there a terminal is a handle GetConsoleMode accepts.
    """
    if not sys.stdin.isatty():
        return False
    if sys.platform != "win32":
        return True
    import ctypes
    import msvcrt

    try:
        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
    except (OSError, ValueError, AttributeError):
        return True  # no descriptor to ask about; isatty() already said yes
    mode = ctypes.c_uint32()
    return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))


def _confirm(yes: bool) -> bool:
    """Require explicit consent for every non-dry-run filesystem mutation."""
    if yes:
        return True
    if not _stdin_is_terminal():
        print("Non-interactive install requires --yes.", file=sys.stderr)
        return False
    return input("Apply these changes? [y/N] ").strip().lower() in {"y", "yes"}


def _launcher(override: Path | None) -> Path:
    """A frozen bundle registers its executable, never its internal Python script.

    A staged update registers the executable the user unpacked, never its own
    copy under versions/: clients must keep starting the registered program,
    which hands over, or a later update and rollback would never run.
    """
    if override is not None:
        return override.expanduser().absolute()
    if getattr(sys, "frozen", False):
        return update_staging.registered_executable(Path(sys.executable).absolute())
    return Path(sys.argv[0]).expanduser().absolute()


def _setup(args: argparse.Namespace) -> int:
    """Install only client-owned skills and register the durable stdio launcher."""
    executable = _launcher(args.server_executable)
    if args.client == "opencode":
        return _setup_opencode(args, executable)
    try:
        command = client_config.registration_argv(args.client, executable)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    destination = (
        installer.codex_skills_dir()
        if args.client == "codex"
        else installer.claude_code_skills_dir()
    )
    label = "Codex" if args.client == "codex" else "Claude Code"
    stopped = _install_skills(args, destination, command, label, executable)
    if stopped is not None:
        return stopped
    registration = client_config.register_client(args.client, executable)
    if not registration.registered:
        reason = "failed" if registration.client_cli_available else "was not available"
        print(f"Automatic connection to {args.client} {reason}.")
        if registration.existing_command is not None:
            _explain_existing_registration(registration.existing_command, "this Connect file")
            return 1
        if args.client == "codex":
            print("You can connect in the app without installing a command-line tool:")
            print("Settings > MCP servers > Add server; choose STDIO.")
            print("Name: battlemap")
            print(f"Command: {executable}")
            print("Leave arguments empty, save, then restart the connection.")
        print("If the client command-line tool is available, you can also run:")
        print(_display_command(registration.manual_command or command))
        return 1
    print(f"Registered battlemap with {args.client}.")
    print("Setup complete. Fully quit and reopen your AI client to load the connection.")
    print("In Dungeondraft, enable Battlemap MCP Bridge and open a map before using it.")
    return 0


def _setup_opencode(args: argparse.Namespace, executable: Path) -> int:
    """Install skills for OpenCode and connect it.

    OpenCode 2.x registers through its own `opencode mcp add --global`. That
    command silently replaces an entry of the same name, so an existing
    entry is checked first and one running another command is left alone.
    Without that command (OpenCode 1.x, or no `opencode` on PATH), setup
    shows the entry to paste instead: it never edits the file itself.
    """
    try:
        entry = client_config.opencode_entry(executable)
        command = client_config.opencode_registration_argv(executable)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    destination = installer.opencode_skills_dir()
    config = client_config.opencode_config_path()
    stopped = _install_skills(args, destination, command, "OpenCode", executable)
    if stopped is not None:
        return stopped
    existing = client_config.opencode_registered_command(config)
    if existing == entry["command"]:
        print(f"OpenCode already runs this companion as `battlemap` ({config}).")
        print("Setup complete. Fully quit and reopen OpenCode to load the connection.")
        return 0
    if existing is not None:
        print(f"OpenCode's `battlemap` entry in {config} runs another command:")
        print(f"  {' '.join(existing)}")
        print("Replace its command with this companion's:")
        print(f"  {json.dumps(entry['command'])}")
        return 1
    registration = client_config.register_opencode(executable)
    if registration.registered:
        print("Registered battlemap with OpenCode.")
        print("Setup complete. Fully quit and reopen OpenCode, then run: opencode mcp list")
        print("If it says no MCP servers are configured, wait a few seconds and run it")
        print("again: OpenCode's background service loads them after it starts.")
        return 0
    if registration.manual_command is not None:
        print("`opencode mcp add` failed. You can run it yourself:")
        print(_display_command(registration.manual_command))
        print("or add the entry below by hand.")
    elif registration.client_cli_available:
        print("This OpenCode cannot add a server itself (that arrived in OpenCode 2),")
        print("or its config is not plain JSON, so add this yourself.")
    else:
        print("The opencode command was not found, so add this yourself.")
    print(f'In {config}, inside "mcp" (create it if missing), add:')
    print(json.dumps({"battlemap": entry}, indent=2)[1:-1].rstrip())
    print("Then fully quit and reopen OpenCode, and run: opencode mcp list")
    return 0


def _install_skills(
    args: argparse.Namespace,
    destination: Path,
    command: list[str],
    label: str,
    executable: Path,
) -> int | None:
    """Show the plan, confirm, install and report skills for setup.

    Returns the exit code when setup stops here (a dry run, no confirmation,
    a failure), or None to go on and register the client.
    """
    plan = installer.plan_codex_skills_install(destination, datetime.now(UTC))
    print(f"install {args.client} skills: {destination}")
    print(f"register launcher: {_display_command(command)}")
    if args.dry_run:
        return 0
    if not _confirm(args.yes):
        return 2
    try:
        result = installer.apply_codex_skills_install(plan, force=args.force)
    except (installer.InstallConflictError, OSError) as exc:
        print(f"Skills installation failed at {destination}: {exc}", file=sys.stderr)
        return 1
    _report_skills(label, result, executable, args.client)
    return None


def _report_skills(
    label: str,
    result: installer.CodexSkillsInstallResult,
    executable: Path,
    client: str,
) -> None:
    """Say what happened: existing skills are kept, not replaced, without --force."""
    if result.installed:
        print(f"Installed {label} skills in {result.destination}.")
    if result.kept:
        names = ", ".join(path.name for path in result.kept)
        print(f"Kept {len(result.kept)} existing {label} skill folders that differ from this")
        print(f"version, in case they hold your own edits: {names}")
        print("To replace them (your copies are backed up first), open a terminal in:")
        print(f"  {executable.parent}")
        print("and run:")
        prefix = ".\\" if sys.platform == "win32" else "./"
        print(f"  {prefix}{executable.name} setup --force --client {client}")
    elif not result.installed:
        print(f"{label} skills are already current in {result.destination}.")


def _explain_existing_registration(command: str, retry: str) -> None:
    """Name the entry `claude mcp add` refused to replace, instead of guessing."""
    print('Claude Code already has a connection named "battlemap", which runs:')
    print(f"  {command}")
    if not Path(command).exists():
        print("That file no longer exists, so the old connection cannot start.")
    print("Setup does not replace another connection by itself. Remove the old one:")
    print("claude mcp remove --scope user battlemap")
    print(f"Then run {retry} again.")
    if Path(command).exists():
        print("Keep the old companion until this succeeds.")


def _report_update() -> None:
    """Say so loudly when a newer release exists; say nothing otherwise."""
    notice = updates.check_now()
    if notice is None:
        return
    print()
    print("=" * 72)
    print(f"UPDATE AVAILABLE: battlemap-mcp {notice['latest']} (you have {notice['installed']})")
    # The notice says how to update this kind of install. Links stay whole.
    print(textwrap.fill(notice["message"], 72, break_long_words=False, break_on_hyphens=False))
    if notice.get("one_step"):
        print("From a terminal: battlemap-mcp update")
    print(f"Releases: {notice['url']}")
    print("=" * 72)


def _update(args: argparse.Namespace) -> int:
    """The user's own update command: preview, ask, then stage (`update_typed`)."""
    if updates.disabled_by() == "panel" and not _stdin_is_terminal():
        # The panel's setting gives way only to a person answering in a terminal.
        # Friction, not proof: a program with a shell can still fake a terminal.
        print(
            "Check for updates is turned off in Dungeondraft's Battlemap MCP Bridge panel. With it "
            "off, this command only runs in a terminal where you answer its question "
            "yourself; --yes is not enough. Nothing was checked or downloaded.",
            file=sys.stderr,
        )
        return 2
    preview = companion_update.update_typed()
    companion_update.print_reply(preview)
    if preview["state"] != "available":
        return 1 if preview["state"] in {"refused", "unavailable"} else 0
    if not _confirm(args.yes):
        return 2
    staged = companion_update.update_typed(confirm=True)
    companion_update.print_reply(staged)
    if staged["state"] != "staged":
        return 1
    if args.install_bridge and staged.get("bridge", {}).get("output") is not None:
        if not _confirm(args.yes):
            return 2
        installed = companion_update.update_typed(confirm=True, install_bridge=True)
        companion_update.print_reply(installed)
        return 0 if installed.get("bridge", {}).get("ok") else 1
    return 0


def _brief_doctor(report: installer.DoctorReport, *, live: bool) -> int:
    if report.status != "healthy":
        print("The mod files need attention.")
        print(f"Expected folder: {report.destination}")
        print("Extract the matching mod ZIP into the folder selected under Dungeondraft > Mods.")
        print("Keep one Battlemap MCP Bridge copy, then fully quit and reopen Dungeondraft.")
        return 1
    if not live:
        print("Mod files are ready. Use doctor --live --brief to check the connection.")
        return 0
    identity = installer.live_bridge_identity()
    if identity.status == "current":
        print("Ready: connected to Battlemap MCP Bridge. The mod matches this companion.")
        print("Keep a map open in Dungeondraft. Reopen your AI client after first-time setup.")
        return 0
    if identity.status == "unavailable":
        print("Not connected yet.")
        print(
            "Start Dungeondraft, enable Battlemap MCP Bridge under Mods, then open or create a map."
        )
        print("Wait for loading to finish and close any dialogs, then check again.")
    else:
        print("Dungeondraft is running a different or older Battlemap MCP Bridge.")
        if identity.status == "untrusted":
            print(identity.detail)
        print("Use the mod ZIP from the same release as this companion. Keep only one copy.")
        print("Fully quit and reopen Dungeondraft, then open your map and check again.")
    return 1


def _display_command(command: list[str]) -> str:
    """Render recovery commands using the platform's command-line quoting."""
    return subprocess.list2cmdline(command) if sys.platform == "win32" else shlex.join(command)
