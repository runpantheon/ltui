#!/usr/bin/env python3
"""ltui — a fast, clean TUI for Linear.

Copyright (C) 2026 Gheat / Pantheon
This program is free software licensed under the GNU GPL v3 or later;
you may redistribute and modify it only under those terms. Distributed
WITHOUT ANY WARRANTY. Commercial licenses are available from Pantheon
(dual licensing) — see the repository README. See also the LICENSE file.
"""

from __future__ import annotations

__version__ = "0.17.0"

import asyncio
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import tomllib
import webbrowser
from collections.abc import Iterable
from functools import partial
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
from rich.cells import cell_len
from rich.console import Group
from rich.markup import escape
from rich.table import Table
from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult, SuspendNotSupported, SystemCommand
from textual.binding import Binding
from textual.color import Color as TColor
from textual.command import CommandPalette
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.keys import format_key
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, Footer, Input, Markdown, OptionList, Static, TextArea
from textual.widgets.option_list import Option
from textual.worker import WorkerState

API_URL = "https://api.linear.app/graphql"
CONFIG = Path.home() / ".config/linear-cli/config.toml"
LTUI_CONFIG = Path.home() / ".config/ltui/config.toml"
LTUI_JSON_CONFIG = Path.home() / ".config/ltui/config.json"
# Linear desktop's "Work on issue -> Custom script" hook; reused verbatim.
LINEAR_CODING_TOOLS = Path.home() / ".linear/coding-tools.json"
# Mirrors Linear's "Prompt template" setting so ltui builds the same prompt.
LINEAR_PROMPT_TEMPLATE = Path.home() / ".linear/prompt-template.txt"
PLACEHOLDER = re.compile(r"\{\{([A-Za-z][\w.]*)\}\}")
# terminal colour / cursor sequences, so a script's coloured stderr reads
# as plain text in a toast
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
SCRIPT_OUTPUT_LINES = 3  # the tail of stdout / stderr worth putting in a toast
STATE_FILE = Path.home() / ".local/state/ltui/state.json"
CACHE_DIR = Path.home() / ".cache/ltui"
AUTO_REFRESH_SECONDS = 180

# ── palette (catppuccin mocha) ────────────────────────────────────────────
C_TEXT = "#cdd6f4"
C_SUB = "#a6adc8"
C_DIM = "#6c7086"
C_FAINT = "#45475a"
C_VFAINT = "#313244"
C_BLUE = "#89b4fa"
C_LAV = "#b4befe"
C_PEACH = "#fab387"
C_GREEN = "#a6e3a1"
C_RED = "#f38ba8"
C_MAUVE = "#cba6f7"

_PALETTE = dict(
    C_TEXT=C_TEXT, C_SUB=C_SUB, C_DIM=C_DIM, C_FAINT=C_FAINT, C_VFAINT=C_VFAINT,
    C_BLUE=C_BLUE, C_LAV=C_LAV, C_PEACH=C_PEACH, C_GREEN=C_GREEN, C_RED=C_RED,
    C_MAUVE=C_MAUVE,
)
_PALETTE_ANSI = dict(
    C_TEXT="default", C_SUB="white", C_DIM="bright_black", C_FAINT="bright_black",
    C_VFAINT="bright_black", C_BLUE="blue", C_LAV="bright_blue", C_PEACH="yellow",
    C_GREEN="green", C_RED="red", C_MAUVE="magenta",
)


def set_palette(ansi: bool) -> None:
    """Swap the chrome palette; `system` draws it in terminal ANSI colors."""
    globals().update(_PALETTE_ANSI if ansi else _PALETTE)

# ── themes ────────────────────────────────────────────────────────────────
_ACCENTS = dict(
    success=C_GREEN, warning="#f9e2af", error=C_RED, dark=True
)

THEMES = [
    Theme(
        name="mocha",
        primary=C_BLUE, secondary=C_MAUVE, accent="#f5c2e7",
        background="#1e1e2e", surface="#313244", panel="#181825",
        foreground=C_TEXT, **_ACCENTS,
        variables={
            "ltui-border": "#45475a",
            "ltui-border-focus": C_BLUE,
            "ltui-border-detail": C_LAV,
            "ltui-modal-bg": "#181825",
            "ltui-cursor": "#3e4869",
            "ltui-overlay": "black 40%",
            "scrollbar": "#313244",
            "scrollbar-hover": "#45475a",
            "scrollbar-active": "#585b70",
            "scrollbar-background": "#181825",
            "screen-selection-background": "#b4befe 35%",
            "input-selection-background": "#b4befe 35%",
        },
    ),
    Theme(
        name="void",
        primary=C_BLUE, secondary=C_MAUVE, accent="#f5c2e7",
        background="#000000", surface="#101018", panel="#070709",
        foreground=C_TEXT, **_ACCENTS,
        variables={
            "ltui-border": "#26262e",
            "ltui-border-focus": C_BLUE,
            "ltui-border-detail": C_LAV,
            "ltui-modal-bg": "#0a0a10",
            "ltui-cursor": "#1e2a4a",
            "ltui-overlay": "black 40%",
            "scrollbar": "#1e1e28",
            "scrollbar-hover": "#2c2c38",
            "scrollbar-active": "#3c3c4a",
            "scrollbar-background": "#0a0a10",
            "screen-selection-background": "#b4befe 30%",
            "input-selection-background": "#b4befe 30%",
        },
    ),
    Theme(
        name="onyx",
        primary="#9aa5b5", secondary="#7d8494", accent="#b8c0cc",
        background="#0e0e11", surface="#1b1b20", panel="#131317",
        foreground="#d4d6dd", **_ACCENTS,
        variables={
            "ltui-border": "#33333c",
            "ltui-border-focus": "#9aa5b5",
            "ltui-border-detail": "#b8c0cc",
            "ltui-modal-bg": "#141419",
            "ltui-cursor": "#2b303b",
            "ltui-overlay": "black 40%",
            "scrollbar": "#2a2a32",
            "scrollbar-hover": "#3a3a44",
            "scrollbar-active": "#4a4a56",
            "scrollbar-background": "#131317",
            "screen-selection-background": "#b8c0cc 30%",
            "input-selection-background": "#b8c0cc 30%",
        },
    ),
    # no background at all — the terminal's own background (and any
    # blur/transparency it has) shows through
    Theme(
        name="clear",
        primary="#8a93a5", secondary="#6f7787", accent="#a9b1c0",
        background="ansi_default", surface="ansi_default", panel="ansi_default",
        foreground=C_TEXT, **_ACCENTS,
        variables={
            "ltui-border": "#3c3f4a",
            "ltui-border-focus": "#8a93a5",
            "ltui-border-detail": "#a9b1c0",
            "ltui-modal-bg": "#16161d",
            "ltui-cursor": "#282c38",
            "ltui-overlay": "transparent",
            "scrollbar": "#3c3f4a",
            "scrollbar-hover": "#4a4e5a",
            "scrollbar-active": "#5a5f6d",
            "scrollbar-background": "transparent",
            "screen-selection-background": "#3f4655",
            "input-selection-background": "#3f4655",
        },
    ),
    # your terminal's own ANSI palette + no background: a custom kitty /
    # alacritty theme becomes the ltui theme
    Theme(
        name="system",
        primary="ansi_blue", secondary="ansi_magenta", accent="ansi_cyan",
        background="ansi_default", surface="ansi_default", panel="ansi_default",
        foreground="ansi_default",
        success="ansi_green", warning="ansi_yellow", error="ansi_red", dark=True,
        variables={
            "ltui-border": "ansi_bright_black",
            "ltui-border-focus": "ansi_blue",
            "ltui-border-detail": "ansi_bright_blue",
            "ltui-modal-bg": "ansi_black",
            "ltui-cursor": "ansi_bright_black",
            "ltui-overlay": "transparent",
            "scrollbar": "ansi_bright_black",
            "scrollbar-hover": "ansi_bright_black",
            "scrollbar-active": "ansi_blue",
            "scrollbar-background": "ansi_default",
            "screen-selection-background": "ansi_cyan",
            "screen-selection-foreground": "ansi_black",
            "input-selection-background": "ansi_cyan",
        },
    ),
]
THEME_NAMES = [t.name for t in THEMES]

TYPE_RANK = {
    "triage": 0,
    "started": 1,
    "unstarted": 2,
    "backlog": 3,
    "completed": 4,
    "canceled": 5,
    "duplicate": 6,
}

PRIORITIES = [(1, "Urgent"), (2, "High"), (3, "Medium"), (4, "Low"), (0, "No priority")]

INITIATIVE_RANK = {
    "Active": 0,
    "Planned": 1,
    "Proposed": 2,
    "Completed": 3,
    "Canceled": 4,
}

GROUP_MODES = ["status", "project", "initiative"]
# order of tickets inside a group: freshest first, or most urgent first
SORT_MODES = ["recent", "priority"]

# the due-date column takes 8 columns off the title. Below this list width —
# roughly a half-screen list with the detail panel open — the title has none to
# spare, so the column steps aside and the detail panel carries the date.
DUE_COL_MIN_WIDTH = 60

# the "every team at once" board. A pseudo-team so the sidebar, the state file
# and the staleness guards can all keep treating the scope as one selectable
# thing; ALL_TEAMS_ID is not a real Linear id and must never reach the API.
ALL_TEAMS_ID = "*"
ALL_TEAMS = {"id": ALL_TEAMS_ID, "key": "ALL", "name": "all teams", "color": None}

# ── graphql ───────────────────────────────────────────────────────────────
ISSUE_FIELDS = """
        id identifier title description url priority branchName dueDate
        updatedAt createdAt
        state { id name color type position }
        assignee { id displayName }
        labels(first: 6) { nodes { id name color } }
        relations(first: 6) { nodes { type relatedIssue { identifier } } }
        inverseRelations(first: 6) { nodes { type issue { identifier } } }
        project { id name color }
        parent { identifier }
        team { id name key color }
"""

QL_BOOT = """
query {
  viewer { id displayName }
  organization { name }
  teams(first: 50) { nodes { id name key color } }
}"""

# a team's board is every open ticket plus the most recently updated closed
# ones. One updatedAt-ordered window for both let busy teams push untouched
# open tickets out behind a run of recently closed ones.
CLOSED_TYPES = ["completed", "canceled", "duplicate"]
PAGE_SIZE = 250  # Linear's maximum page size
CLOSED_LIMIT = 50  # enough for the Done group to show recent work
MAX_OPEN_ISSUES = 2000  # runaway guard: ~8 sequential pages per team

QL_OPEN_ISSUES = f"""
query($teamId: String!, $after: String) {{
  team(id: $teamId) {{
    issues(
      first: {PAGE_SIZE}, after: $after, orderBy: updatedAt,
      filter: {{ state: {{ type: {{ nin: {json.dumps(CLOSED_TYPES)} }} }} }}
    ) {{
      nodes {{ {ISSUE_FIELDS} }}
      pageInfo {{ hasNextPage endCursor }}
    }}
    states {{ nodes {{ id name color type position }} }}
  }}
}}"""

QL_CLOSED_ISSUES = f"""
query($teamId: String!) {{
  team(id: $teamId) {{
    issues(
      first: {CLOSED_LIMIT}, orderBy: updatedAt,
      filter: {{ state: {{ type: {{ in: {json.dumps(CLOSED_TYPES)} }} }} }}
    ) {{
      nodes {{ {ISSUE_FIELDS} }}
    }}
  }}
}}"""


async def fetch_team_issues(gql, team_id: str) -> tuple[list[dict], list[dict], bool]:
    """A team's board: (issues, workflow states, truncated).

    Pages through every open issue (up to MAX_OPEN_ISSUES) and adds the
    CLOSED_LIMIT most recently updated closed ones. `truncated` is True when
    the open issues ran past MAX_OPEN_ISSUES. The first open page and the
    closed issues are fetched concurrently; later pages follow the cursor.
    """
    first, closed = await asyncio.gather(
        gql(QL_OPEN_ISSUES, {"teamId": team_id}),
        gql(QL_CLOSED_ISSUES, {"teamId": team_id}),
    )
    team = first.get("team")
    if not team:
        raise RuntimeError("team not found")
    issues = list(team["issues"]["nodes"])
    page = team["issues"].get("pageInfo") or {}
    truncated = False
    while page.get("hasNextPage") and page.get("endCursor"):
        if len(issues) >= MAX_OPEN_ISSUES:
            truncated = True
            break
        data = await gql(QL_OPEN_ISSUES, {"teamId": team_id, "after": page["endCursor"]})
        issues += data["team"]["issues"]["nodes"]
        page = data["team"]["issues"].get("pageInfo") or {}
    issues += ((closed.get("team") or {}).get("issues") or {}).get("nodes", [])
    # a ticket closed between the two queries could come back from both
    unique = list({i["id"]: i for i in issues}.values())
    return unique, team["states"]["nodes"], truncated

M_CREATE = f"""
mutation($teamId: String!, $title: String!, $desc: String) {{
  issueCreate(input: {{teamId: $teamId, title: $title, description: $desc}}) {{
    success
    issue {{ {ISSUE_FIELDS} }}
  }}
}}"""

QL_COMMENTS = """
query($id: String!) {
  issue(id: $id) {
    parent { identifier title }
    children(first: 25) {
      nodes { identifier title state { name color type } }
    }
    comments(first: 50) {
      nodes { id body createdAt user { displayName } botActor { name } }
    }
  }
}"""

QL_MEMBERS = """
query($teamId: String!) {
  team(id: $teamId) {
    members(first: 50) { nodes { id displayName } }
  }
}"""

# initiatives sit above teams, so this one is workspace-wide rather than
# team-scoped. Issues carry no initiative of their own — the path is
# issue → project → initiative — so we fetch the projects of each
# initiative once and invert that into a project id → initiative map.
QL_INITIATIVES = """
query {
  initiatives(first: 100) {
    nodes {
      id name color icon sortOrder status
      projects(first: 100) { nodes { id } }
    }
  }
}"""

M_STATE = """
mutation($id: String!, $stateId: String!) {
  issueUpdate(id: $id, input: {stateId: $stateId}) {
    success
    issue { id state { id name color type position } }
  }
}"""

M_ASSIGN = """
mutation($id: String!, $assigneeId: String) {
  issueUpdate(id: $id, input: {assigneeId: $assigneeId}) {
    success
    issue { id assignee { id displayName } }
  }
}"""

M_PRIORITY = """
mutation($id: String!, $p: Int!) {
  issueUpdate(id: $id, input: {priority: $p}) { success }
}"""

M_DUE_DATE = """
mutation($id: String!, $dueDate: TimelessDate) {
  issueUpdate(id: $id, input: {dueDate: $dueDate}) {
    success
    issue { id dueDate }
  }
}"""

QL_TEAM_LABELS = """
query($teamId: String!) {
  team(id: $teamId) { labels(first: 100) { nodes { id name color } } }
}"""

QL_TEAM_PROJECTS = """
query($teamId: String!) {
  team(id: $teamId) { projects(first: 100) { nodes { id name color } } }
}"""

M_LABELS = """
mutation($id: String!, $labelIds: [String!]!) {
  issueUpdate(id: $id, input: {labelIds: $labelIds}) {
    success
    issue { id labels(first: 6) { nodes { id name color } } }
  }
}"""

M_PROJECT = """
mutation($id: String!, $projectId: String) {
  issueUpdate(id: $id, input: {projectId: $projectId}) {
    success
    issue { id project { id name color } }
  }
}"""

M_PROJECT_CREATE = """
mutation($name: String!, $teamIds: [String!]!) {
  projectCreate(input: {name: $name, teamIds: $teamIds}) {
    success
    project { id name color }
  }
}"""

M_COMMENT = """
mutation($id: String!, $body: String!) {
  commentCreate(input: {issueId: $id, body: $body}) { success }
}"""

M_DESCRIPTION = """
mutation($id: String!, $description: String!) {
  issueUpdate(id: $id, input: {description: $description}) {
    success
    issue { id description updatedAt }
  }
}"""


def preferred_editor() -> list[str] | None:
    """$VISUAL, then $EDITOR, split shell-style so "code --wait" works.
    None when neither is set, and the caller falls back to an in-app box."""
    for var in ("VISUAL", "EDITOR"):
        raw = os.environ.get(var, "").strip()
        if raw:
            try:
                return shlex.split(raw)
            except ValueError:
                return raw.split()
    return None


def edit_in_editor(cmd: list[str], text: str, suffix: str = ".md") -> str | None:
    """Open `text` in `cmd` on a temp file and return what was saved, or None
    when the editor exits non-zero (vim's :cq), which reads as a cancel.
    Raises OSError when the editor can't be started."""
    fd, name = tempfile.mkstemp(prefix="ltui-", suffix=suffix)
    path = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if subprocess.run([*cmd, str(path)]).returncode != 0:
            return None
        return path.read_text(encoding="utf-8")
    finally:
        path.unlink(missing_ok=True)


def load_user_config() -> dict:
    """~/.config/ltui/config.json — keybinds + options. Read once at startup."""
    try:
        return json.loads(LTUI_JSON_CONFIG.read_text())
    except FileNotFoundError:
        return {}
    except Exception as e:
        print(f"ltui: ignoring invalid config.json ({e})", file=sys.stderr)
        return {}


USER_CONFIG = load_user_config()
CONFIG_OPTIONS = USER_CONFIG.get("options", {}) if isinstance(USER_CONFIG, dict) else {}

# action -> (default keys, footer label or None). every action here can be
# remapped in config.json under "keybinds"; a value may be a key or a list.
DEFAULT_KEYBINDS = {
    "new_ticket": (["n"], "new"),
    "change_status": (["s"], "status"),
    "add_comment": (["c"], "comment"),
    "edit_description": (["e"], None),
    "filter": (["slash"], "filter"),
    "toggle_mine": (["m"], "mine"),
    "clear_filters": (["C"], None),
    "toggle_group": (["v"], "group"),
    "toggle_sort": (["S"], None),
    "toggle_hidden": (["h"], None),
    "pick_hidden_states": (["H"], None),
    "pick_project": (["V"], None),
    "cycle_theme": (["t"], "theme"),
    "toggle_sidebar": (["b"], None),
    "open_settings": (["comma"], None),
    "help": (["question_mark"], "help"),
    "quit": (["q"], "quit"),
    "refresh": (["r"], None),
    "change_priority": (["p"], None),
    "change_due_date": (["d"], None),
    "edit_labels": (["l"], None),
    "move_project": (["P"], None),
    "change_assignee": (["a"], None),
    "open_browser": (["o"], None),
    "yank": (["y"], None),
    "run_script": (["x"], None),
    # vim layer (additive)
    "next_group": (["right_square_bracket"], None),
    "prev_group": (["left_square_bracket"], None),
    "command_palette": (["colon", "ctrl+p"], None),
    # lateral arrows walk the panes: teams ◂ issues ▸ detail
    "focus_left": (["left"], None),
    "focus_right": (["right"], None),
}


def _key_list(value) -> list[str]:
    """A config key value — "x" or ["x", "ctrl+x"] — as a list; [] if invalid."""
    if isinstance(value, str) and value:
        return [value]
    if isinstance(value, list) and value and all(isinstance(k, str) and k for k in value):
        return list(value)
    return []


def merged_keybinds(user_keybinds: dict | None = None) -> dict[str, list[str]]:
    """action -> keys, defaults overlaid with config.json "keybinds". Fail-safe:
    a bad entry falls back to the default keys for that action."""
    if user_keybinds is None:
        user_keybinds = USER_CONFIG.get("keybinds", {}) if isinstance(USER_CONFIG, dict) else {}
    if not isinstance(user_keybinds, dict):
        user_keybinds = {}
    return {
        action: _key_list(user_keybinds.get(action)) or keys
        for action, (keys, _label) in DEFAULT_KEYBINDS.items()
    }


def script_output_text(raw: bytes) -> str:
    """The last few non-blank lines of a script's stdout or stderr, colour
    codes stripped — what fits in a toast, and where a script's result or
    error usually is."""
    text = ANSI_ESCAPE.sub("", raw.decode("utf-8", "replace"))
    lines = [ln.rstrip() for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[-SCRIPT_OUTPUT_LINES:])


def load_scripts(config: dict | None = None) -> tuple[list[dict], list[str]]:
    """config.json "scripts" — extra custom scripts beyond `x`'s
    coding-tools.json one. Each entry is a coding-tools-style {path, args,
    env} plus optional "key" (a key or list), "name" (palette title),
    "description" (palette subtitle + help overlay), "message" (the toast
    shown on launch, with the same {{...}} placeholders as args) and
    "done_message" (the toast shown when it exits 0, which can also use
    {{stdout}}). Returns the usable
    entries, normalised, and a warning per entry that had to be skipped."""
    if config is None:
        config = USER_CONFIG
    raw = config.get("scripts", []) if isinstance(config, dict) else []
    if not isinstance(raw, list):
        return [], ['config.json: "scripts" must be a list — ignoring it']
    scripts: list[dict] = []
    warnings: list[str] = []
    for i, entry in enumerate(raw):
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path.strip():
            warnings.append(f'config.json: scripts[{i}] has no "path" — skipped')
            continue
        keys = _key_list(entry.get("key"))
        if "key" in entry and not keys:
            warnings.append(f'config.json: scripts[{i}] has an invalid "key" — palette only')
        name = entry.get("name")
        desc = entry.get("description")
        messages = {}
        for field in ("message", "done_message"):
            value = entry.get(field)
            if field in entry and not isinstance(value, str):
                warnings.append(f'config.json: scripts[{i}] "{field}" must be a string — ignoring it')
            messages[field] = value.strip() if isinstance(value, str) else ""
        scripts.append({
            **entry,
            "keys": keys,
            "name": name.strip() if isinstance(name, str) and name.strip()
            else Path(path).name,
            "description": desc.strip() if isinstance(desc, str) else "",
            **messages,
        })
    return scripts, warnings


# Keys a script can't take even though they aren't app actions: the lists'
# and detail panel's own motions, focus movement, and Textual's built-ins.
RESERVED_KEYS = {
    "escape", "enter", "up", "down", "tab", "shift+tab",
    "j", "k", "g", "G", "ctrl+d", "ctrl+u", "ctrl+f", "ctrl+b",
    "ctrl+p", "ctrl+q", "ctrl+c",
}


def bind_scripts(
    scripts: list[dict], keymap: dict[str, list[str]]
) -> tuple[list[tuple[str, int]], list[str]]:
    """(key, script index) pairs to bind, plus a warning for each script key
    dropped because ltui or an earlier script already has it — built-ins
    always win, so a script can't silently steal `s` or `q`."""
    taken = RESERVED_KEYS | {k for keys in keymap.values() for k in keys}
    pairs: list[tuple[str, int]] = []
    warnings: list[str] = []
    for index, script in enumerate(scripts):
        for key in script["keys"]:
            if key in taken:
                warnings.append(
                    f"script “{script['name']}”: key {key} is already bound — skipped"
                )
                continue
            taken.add(key)
            pairs.append((key, index))
    return pairs, warnings


def build_bindings(
    user_keybinds: dict | None = None, scripts: list[dict] | None = None
) -> list:
    """App bindings from defaults + config.json overrides, then one binding
    per custom-script key."""
    keymap = merged_keybinds(user_keybinds)
    bindings = [Binding("escape", "back", show=False)]
    for action, keys in keymap.items():
        label = DEFAULT_KEYBINDS[action][1]
        for i, key in enumerate(keys):
            bindings.append(
                Binding(
                    key,
                    action,
                    label or "",
                    show=bool(label) and i == 0,
                )
            )
    scripts = SCRIPTS if scripts is None else scripts
    for key, index in bind_scripts(scripts, keymap)[0]:
        bindings.append(
            Binding(key, f"run_custom_script({index})", scripts[index]["name"], show=False)
        )
    return bindings


def key_label(key: str) -> str:
    """A Textual key name as the help overlay shows it: slash → /, left → ←,
    ctrl+d stays ctrl+d."""
    *mods, base = key.split("+")
    return "+".join([*mods, format_key(base)])


def keys_label(keymap: dict[str, list[str]], *actions: str) -> str:
    """Keys for one or more actions: x/X for an action with two keys, [ / ]
    for a pair of actions."""
    return " / ".join("/".join(key_label(k) for k in keymap.get(a, [])) for a in actions)


# The help overlay. A row's key is either literal text (bindings that live on
# widgets, not the app) or a tuple of app actions, which is rendered from the
# live keymap so remapped keys show up as remapped.
HELP_SECTIONS = [
    ("navigate", [
        ("ctrl+d / ctrl+u", "half page down / up"),
        (("prev_group", "next_group"), "previous / next group"),
        (("command_palette",), "command palette"),
        ("j/k ↑↓", "move around lists and the detail panel"),
        (("focus_left", "focus_right"), "switch panes — rightward on a ticket opens it"),
        ("g / G", "jump to top / bottom"),
        ("enter", "open ticket detail (click works too)"),
        ("esc", "close panel · dismiss modal · clear filter"),
        ("/ in a picker", "filter its list (esc clears, enter picks)"),
    ]),
    ("ticket", [
        (("new_ticket",), "new ticket in the current team"),
        (("change_status",), "change status"),
        (("change_priority",), "change priority"),
        (("change_due_date",), "set or clear due date"),
        (("edit_labels",), "edit labels"),
        (("move_project",), "move to a project (or create one)"),
        (("change_assignee",), "change assignee (or unassign)"),
        (("add_comment",), "add a comment (ctrl+s to send)"),
        (("edit_description",), "edit description ($VISUAL / $EDITOR, else in-app)"),
        (("yank",), "yank — copy branch / url / identifier"),
        (("open_browser",), "open in browser"),
        (("run_script",), "run custom script (~/.linear/coding-tools.json)"),
    ]),
    ("view", [
        (("filter",), "filter issues"),
        (("toggle_mine",), "toggle mine only"),
        (("clear_filters",), "clear every filter (project, mine, hidden, text)"),
        (("toggle_group",), "group by status / project / initiative"),
        (("toggle_sort",), "sort by recent / priority"),
        (("toggle_hidden",), "show / hide hidden statuses"),
        (("pick_hidden_states",), "choose statuses to hide"),
        (("pick_project",), "filter to a single project"),
        (("toggle_sidebar",), "show / hide the teams sidebar"),
        (("cycle_theme",), "cycle theme"),
        (("open_settings",), "settings"),
        (("refresh",), "refresh"),
    ]),
    ("app", [
        (("help",), "this help"),
        ("ctrl+n / ctrl+p", "next / previous in the command palette or a picker"),
        (("quit",), "quit"),
    ]),
]


def help_sections(
    keymap: dict[str, list[str]], scripts: list[dict]
) -> list[tuple[str, list[tuple[str, str]]]]:
    """HELP_SECTIONS resolved against the live keymap, plus a "scripts"
    section for config.json scripts — each under the keys it actually got,
    or "palette" when it has none."""
    sections = [
        (title, [
            (spec if isinstance(spec, str) else keys_label(keymap, *spec), desc)
            for spec, desc in rows
        ])
        for title, rows in HELP_SECTIONS
    ]
    if scripts:
        bound: dict[int, list[str]] = {}
        for key, index in bind_scripts(scripts, keymap)[0]:
            bound.setdefault(index, []).append(key_label(key))
        sections.append(("scripts", [
            ("/".join(bound.get(i, [])) or "palette", s["description"] or s["name"])
            for i, s in enumerate(scripts)
        ]))
    return sections


SCRIPTS, SCRIPT_WARNINGS = load_scripts()
SCRIPT_WARNINGS += bind_scripts(SCRIPTS, merged_keybinds())[1]


CONFIG_TEMPLATE = """{
  "keybinds": {
    "new_ticket": "n",
    "change_status": "s",
    "add_comment": "c",
    "edit_description": "e",
    "filter": "slash",
    "toggle_mine": "m",
    "clear_filters": "C",
    "toggle_group": "v",
    "toggle_sort": "S",
    "toggle_hidden": "h",
    "pick_hidden_states": "H",
    "pick_project": "V",
    "cycle_theme": "t",
    "toggle_sidebar": "b",
    "open_settings": "comma",
    "help": "question_mark",
    "quit": "q",
    "refresh": "r",
    "change_priority": "p",
    "change_due_date": "d",
    "edit_labels": "l",
    "move_project": "P",
    "change_assignee": "a",
    "open_browser": "o",
    "yank": "y",
    "run_script": "x",
    "next_group": "right_square_bracket",
    "prev_group": "left_square_bracket",
    "command_palette": ["colon", "ctrl+p"],
    "focus_left": "left",
    "focus_right": "right"
  },
  "options": {
    "auto_refresh_seconds": 180,
    "animations": true
  },
  "scripts": []
}
"""


def load_api_key() -> str:
    if key := os.environ.get("LINEAR_API_KEY"):
        return key
    try:
        if key := tomllib.loads(LTUI_CONFIG.read_text()).get("api_key"):
            return key
    except Exception:
        pass
    cfg = tomllib.loads(CONFIG.read_text())
    return cfg["workspaces"][cfg.get("current", "default")]["api_key"]


def save_api_key(key: str) -> None:
    LTUI_CONFIG.parent.mkdir(parents=True, exist_ok=True)
    LTUI_CONFIG.write_text(f'api_key = "{key}"\n')
    LTUI_CONFIG.chmod(0o600)


async def verify_key(key: str) -> str:
    """Check a key against the API; returns 'viewer @ org' or raises."""
    async with httpx.AsyncClient(
        headers={"Authorization": key, "Content-Type": "application/json"},
        timeout=15,
    ) as client:
        resp = await client.post(
            API_URL,
            json={
                "query": "query { viewer { displayName } organization { name } }"
            },
        )
        data = resp.json()
        if data.get("errors"):
            raise RuntimeError(data["errors"][0].get("message", "invalid key"))
        d = data["data"]
        return f"{d['viewer']['displayName']} @ {d['organization']['name']}"


# ── helpers ───────────────────────────────────────────────────────────────
def parse_dt(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def rel_time(iso: str) -> str:
    s = (datetime.now(timezone.utc) - parse_dt(iso)).total_seconds()
    if s < 60:
        return "now"
    if s < 3600:
        return f"{int(s // 60)}m"
    if s < 86400:
        return f"{int(s // 3600)}h"
    if s < 604800:
        return f"{int(s // 86400)}d"
    if s < 2629800:
        return f"{int(s // 604800)}w"
    if s < 31557600:
        return f"{int(s // 2629800)}mo"
    return f"{int(s // 31557600)}y"


def state_icon(state: dict) -> str:
    t = state["type"]
    if t == "started" and "review" in state["name"].lower():
        return "◑"
    return {
        "triage": "◎",
        "backlog": "◌",
        "unstarted": "○",
        "started": "◐",
        "completed": "●",
        "canceled": "⊘",
        "duplicate": "⊘",
    }.get(t, "○")


def priority_cell(p: int) -> Text:
    t = Text()
    if p == 1:
        # nf-md-alert_box: Linear's urgent mark, a filled square with a "!"
        t.append("\U000f0027", style=f"bold {C_PEACH}")
        t.append("  ")
    elif p in (2, 3, 4):
        lit = {2: 3, 3: 2, 4: 1}[p]
        for i, ch in enumerate("▂▄▆"):
            t.append(ch, style=C_SUB if i < lit else C_VFAINT)
    else:
        t.append("···", style=C_VFAINT)
    return t


def block_info(issue: dict) -> tuple[list[str], list[str]]:
    """Identifiers this issue is blocked by, and identifiers it blocks."""
    blocked_by = [
        r["issue"]["identifier"]
        for r in (issue.get("inverseRelations") or {}).get("nodes", [])
        if r["type"] == "blocks"
    ]
    blocks = [
        r["relatedIssue"]["identifier"]
        for r in (issue.get("relations") or {}).get("nodes", [])
        if r["type"] == "blocks"
    ]
    return blocked_by, blocks


def priority_name(p: int) -> str:
    return dict((n, lbl) for n, lbl in PRIORITIES).get(p, "No priority")


def due_date_style(issue: dict, today: date | None = None) -> str:
    """Color a timeless due date without converting it through a timezone."""
    due = issue.get("dueDate")
    if not due:
        return C_DIM
    if issue.get("state", {}).get("type") in {"completed", "canceled", "duplicate"}:
        return C_DIM
    due_day = date.fromisoformat(due)
    today = today or date.today()
    if due_day < today:
        return C_RED
    if due_day == today:
        return C_PEACH
    return C_BLUE


def due_date_label(due: str, today: date | None = None) -> str:
    """Human-readable detail label for Linear's YYYY-MM-DD date scalar."""
    due_day = date.fromisoformat(due)
    today = today or date.today()
    if due_day == today:
        return "today"
    if due_day == today + timedelta(days=1):
        return "tomorrow"
    label = due_day.strftime("%b %d")
    if due_day.year != today.year:
        label += f", {due_day.year}"
    return label


def due_date_cell(due: str) -> str:
    due_day = date.fromisoformat(due)
    return f"\uf133{due_day.month}/{due_day.day}"


def state_sort_key(s: dict):
    rank = TYPE_RANK.get(s["type"], 9)
    pos = s["position"] or 0
    return (rank, -pos if s["type"] == "started" else pos)


def priority_rank(p: int | None) -> int:
    # Linear's 0 means "no priority" — it belongs after Low, not before Urgent
    return p if p else 5


def issue_sort_key(i: dict, sort_by: str = "recent"):
    # most recently updated first within each group; in priority mode the
    # most urgent come first and recency only breaks ties
    recency = -parse_dt(i["updatedAt"]).timestamp()
    if sort_by == "priority":
        return (priority_rank(i.get("priority")), recency)
    return (recency,)


def hide_state(issue: dict, hidden: set[str]) -> bool:
    """Whether an issue's status is one the user chose to hide. Statuses are
    matched by name, case-insensitively: workflow states are team-scoped, so
    a name is what lets one choice cover every team's "Duplicate"."""
    return ((issue.get("state") or {}).get("name") or "").lower() in hidden


def initiative_sort_key(init: dict):
    # live work first, then the workspace's own manual ordering
    rank = INITIATIVE_RANK.get(init.get("status") or "", 9)
    return (rank, init.get("sortOrder") or 0.0, init.get("name") or "")


def state_group_key(s: dict, merged: bool) -> str:
    """What decides that two rows share a status header.

    Workflow states are team-scoped, so the same "In Progress" is a different
    state id on every team. A board spanning teams has to group on the pair
    that is stable across them instead.
    """
    if merged:
        return f"{s['type']}\x00{s['name']}"
    return s["id"]


def load_state() -> dict:
    try:
        return json.loads(STATE_FILE.read_text())
    except Exception:
        return {}


def save_state(data: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(data))
    except Exception:
        pass


def read_cache(name: str) -> dict | None:
    try:
        return json.loads((CACHE_DIR / f"{name}.json").read_text())
    except Exception:
        return None


def write_cache(name: str, data: dict) -> None:
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / f"{name}.json").write_text(json.dumps(data))
    except Exception:
        pass


def clear_cache() -> int:
    count = 0
    try:
        for f in CACHE_DIR.glob("*.json"):
            f.unlink()
            count += 1
    except Exception:
        pass
    return count


# ── widgets ───────────────────────────────────────────────────────────────
def pop_in(widget, duration: float = 0.15) -> None:
    """Fade a freshly mounted container into place.

    (offset/slide animation isn't supported for ScalarOffset in textual 8.x,
    so this is opacity-only — still reads as motion at 150ms.)
    """
    if not CONFIG_OPTIONS.get("animations", True):
        return
    widget.styles.opacity = 0.0
    widget.styles.animate("opacity", 1.0, duration=duration, easing="out_cubic")


SPINNER_FRAMES = "\u280b\u2819\u2839\u2838\u283c\u2834\u2826\u2827\u2807\u280f"

FX_TICK = 0.12  # seconds per animation frame
FX_REST_TICKS = 26  # pause between wave sweeps (~3s)


def wave_markup(s: str, pos: int, base: str, hi: str) -> str:
    """One traveling letter, bolded + capitalized: gheatmc -> gHeatmc -> ..."""
    out = []
    for i, ch in enumerate(s):
        e = escape(ch)
        if i == pos:
            out.append(f"[bold {hi}]{e.upper()}[/]")
        else:
            out.append(f"[{base}]{e}[/]")
    return "".join(out)


class NavList(OptionList):
    BINDINGS = [
        Binding("j", "cursor_down", show=False),
        Binding("k", "cursor_up", show=False),
        Binding("g", "first", show=False),
        Binding("G", "last", show=False),
        Binding("ctrl+d", "page_down", show=False),
        Binding("ctrl+u", "page_up", show=False),
        Binding("ctrl+f", "page_down", show=False),
        Binding("ctrl+b", "page_up", show=False),
    ]

    def _snap_to_enabled(self, direction: int) -> None:
        """Page motions can land on a disabled header; nudge to a real row."""
        if not self.option_count:
            return
        i = self.highlighted
        if i is None:
            i = 0 if direction > 0 else self.option_count - 1
        elif not self.get_option_at_index(i).disabled:
            return
        order = range(i, self.option_count) if direction > 0 else range(i, -1, -1)
        fallback = range(i, -1, -1) if direction > 0 else range(i, self.option_count)
        for scan in (order, fallback):
            for j in scan:
                if not self.get_option_at_index(j).disabled:
                    self.highlighted = j
                    return

    def action_first(self) -> None:
        """Jump to the top of the list, not just to the first *option*.

        OptionList.action_first only assigns `highlighted`, so when the
        highlight already sits on the first enabled row the reactive never
        changes and nothing scrolls — leaving the disabled group header above
        it stranded off-screen. Scroll home regardless of where the highlight
        was: `g` means the top of the list.
        """
        super().action_first()
        self.scroll_home(animate=False)

    def action_last(self) -> None:
        """Mirror of `action_first` for `G`."""
        super().action_last()
        self.scroll_end(animate=False)

    def action_page_down(self) -> None:
        super().action_page_down()
        self._snap_to_enabled(1)

    def action_page_up(self) -> None:
        super().action_page_up()
        self._snap_to_enabled(-1)

    def on_resize(self, event) -> None:
        if self.id == "issues":
            app = self.app
            if getattr(app, "_issues", None):
                app.call_later(app.render_issues)


class DetailScroll(VerticalScroll):
    can_focus = True
    BINDINGS = [
        Binding("j", "scroll_down", show=False),
        Binding("k", "scroll_up", show=False),
        Binding("ctrl+d", "page_down", show=False),
        Binding("ctrl+u", "page_up", show=False),
        Binding("ctrl+f", "page_down", show=False),
        Binding("ctrl+b", "page_up", show=False),
        # VerticalScroll grabs ←/→ for horizontal scroll (a no-op here);
        # reroute them to pane navigation instead
        Binding("left", "app.focus_left", show=False),
        Binding("right", "app.focus_right", show=False),
    ]


class LtuiCommandPalette(CommandPalette):
    """Textual's palette plus emacs/readline-style ctrl+n / ctrl+p to move
    through the results. Screen bindings beat the app's ctrl+p (open the
    palette), so inside the palette ctrl+p means "previous" instead."""

    BINDINGS = [
        Binding("ctrl+n", "cursor_down", "Next command", show=False),
        Binding("ctrl+p", "command_list('cursor_up')", "Previous command", show=False),
    ]


class FilterInput(Input):
    BINDINGS = [Binding("escape", "dismiss_filter", show=False)]

    def action_dismiss_filter(self) -> None:
        self.value = ""
        self.remove_class("visible")
        self.app.query_one("#issues").focus()


class Splitter(Static):
    """A 1-cell drag handle between panels; drag to resize, double-click to reset."""

    can_focus = False
    ALLOW_SELECT = False  # a drag here resizes; it must not start text selection

    def __init__(
        self,
        target: str,
        invert: bool = False,
        min_width: int = 16,
        max_width: int = 100,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self._target = target
        self._invert = invert
        self._min = min_width
        self._max = max_width
        self._drag_x: int | None = None
        self._start_w: int = 0

    def on_mouse_down(self, event) -> None:
        self._drag_x = event.screen_x
        self._start_w = self.app.query_one(self._target).outer_size.width
        self.capture_mouse()
        self.add_class("dragging")

    def on_mouse_move(self, event) -> None:
        if self._drag_x is None:
            return
        delta = event.screen_x - self._drag_x
        if self._invert:
            delta = -delta
        cap = min(self._max, self.app.size.width - 50)
        width = max(self._min, min(self._start_w + delta, cap))
        self.app.query_one(self._target).styles.width = width

    def on_mouse_up(self, event) -> None:
        if self._drag_x is None:
            return
        self._drag_x = None
        self.release_mouse()
        self.remove_class("dragging")
        save_layout = getattr(self.app, "_save_layout", None)
        if save_layout is not None:
            save_layout()

    def on_click(self, event) -> None:
        if getattr(event, "chain", 1) == 2:  # double-click: back to default width
            self.app.query_one(self._target).styles.width = None
            save_layout = getattr(self.app, "_save_layout", None)
            if save_layout is not None:
                save_layout(reset=self._target)


# list modals grow to fit their longest row: box border + padding, the
# option's own padding, and room for the scrollbar
PICKER_MIN_WIDTH = 44
LABELS_MIN_WIDTH = 46
LIST_CHROME = 8


def hanging(row):
    """A list row that wraps under its label, not under its icon: a Text
    starting with one icon glyph and a space becomes a two-column grid.
    Rows set to no_wrap (they truncate with …) and anything else pass
    through unchanged."""
    if not isinstance(row, Text) or row.no_wrap:
        return row
    plain = row.plain
    if len(plain) < 3 or plain[1] != " " or plain[0].isascii():
        return row
    icon, label = row.divide([2])
    grid = Table.grid()
    grid.add_column(width=cell_len(icon.plain), no_wrap=True)
    grid.add_column(ratio=1)
    grid.add_row(icon, label)
    return grid


def fit_width(rows, minimum: int, chrome: int) -> int:
    """A modal width (cells) that fits the longest row on one line, never
    narrower than `minimum`. `chrome` covers borders, padding and the
    scrollbar; the CSS max-width caps it on narrow screens."""
    longest = max(
        (cell_len(r.plain) for r in rows if isinstance(r, Text)), default=0
    )
    return max(minimum, longest + chrome)


class PickerSearch(Input):
    """The picker's `/` filter. Arrows and enter drive the list below while
    the cursor stays here; esc clears the filter rather than closing."""

    BINDINGS = [
        Binding("escape", "clear_search", show=False),
        Binding("down", "screen.move(1)", show=False),
        Binding("up", "screen.move(-1)", show=False),
    ]

    def action_clear_search(self) -> None:
        self.screen.close_search()


class PickerModal(ModalScreen):
    """A list to pick one option from. `/` opens a filter; options whose ids
    are in `pinned` stay visible while it's narrowing (e.g. "all projects"),
    and `match_text` overrides the text an option is matched on (by default
    its visible label)."""

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("slash", "search", show=False),
        # screen bindings beat the app's ctrl+p (command palette)
        Binding("ctrl+n", "move(1)", show=False),
        Binding("ctrl+p", "move(-1)", show=False),
    ]

    def __init__(
        self,
        title: str,
        options: list[Option],
        pinned: Iterable[str] = (),
        match_text: dict[str, str] | None = None,
    ) -> None:
        super().__init__()
        self._title = title
        self._options = options
        self._pinned = set(pinned)
        self._match_text = match_text or {}

    def compose(self) -> ComposeResult:
        with Vertical(id="picker-box"):
            yield Static(self._title, id="picker-title")
            yield PickerSearch(placeholder="filter…", id="picker-search")
            yield NavList(*map(self._shown, self._options), id="picker-list")

    def on_mount(self) -> None:
        box = self.query_one("#picker-box")
        box.styles.width = fit_width(
            (o.prompt for o in self._options), PICKER_MIN_WIDTH, LIST_CHROME
        )
        pop_in(box)
        self.query_one("#picker-list").focus()

    @staticmethod
    def _shown(option: Option) -> Option:
        """The on-screen copy of an option. The original keeps its plain
        Text prompt, which the / filter matches on."""
        return Option(hanging(option.prompt), id=option.id, disabled=option.disabled)

    def _text_for(self, option: Option) -> str:
        if option.id in self._match_text:
            return self._match_text[option.id]
        prompt = option.prompt
        return prompt.plain if isinstance(prompt, Text) else str(prompt)

    def visible_options(self, query: str) -> list[Option]:
        query = query.strip().lower()
        if not query:
            return list(self._options)
        return [
            o for o in self._options
            if o.id in self._pinned or query in self._text_for(o).lower()
        ]

    @on(Input.Changed, "#picker-search")
    def _filter(self, event: Input.Changed) -> None:
        shown = self.visible_options(event.value)
        ol = self.query_one("#picker-list", NavList)
        ol.clear_options()
        ol.add_options(map(self._shown, shown))
        # land on the first real match, not a pinned row above it
        first = next(
            (n for n, o in enumerate(shown)
             if not o.disabled and (o.id not in self._pinned or not event.value.strip())),
            next((n for n, o in enumerate(shown) if not o.disabled), None),
        )
        ol.highlighted = first

    @on(Input.Submitted, "#picker-search")
    def _submit(self) -> None:
        ol = self.query_one("#picker-list", NavList)
        if ol.highlighted is not None:
            self.dismiss(ol.get_option_at_index(ol.highlighted).id)

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def action_search(self) -> None:
        search = self.query_one("#picker-search", PickerSearch)
        search.add_class("visible")
        search.focus()

    def close_search(self) -> None:
        search = self.query_one("#picker-search", PickerSearch)
        search.value = ""  # fires Changed, which restores the full list
        search.remove_class("visible")
        self.query_one("#picker-list").focus()

    def action_move(self, step: int) -> None:
        ol = self.query_one("#picker-list", NavList)
        if step > 0:
            ol.action_cursor_down()
        else:
            ol.action_cursor_up()

    def action_cancel(self) -> None:
        self.dismiss(None)


class DueDateModal(ModalScreen):
    """Date-only editor; an empty submitted value means remove the due date."""

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "submit", show=False),
    ]

    def __init__(self, identifier: str, current: str | None) -> None:
        super().__init__()
        self._identifier = identifier
        self._current = current or ""

    def compose(self) -> ComposeResult:
        with Vertical(id="duedate-box"):
            yield Static(f"due date · {self._identifier}", id="duedate-title")
            yield Input(
                value=self._current,
                placeholder="YYYY-MM-DD",
                id="duedate-input",
            )
            with Horizontal(id="duedate-presets"):
                yield Button("today", id="duedate-today")
                yield Button("tomorrow", id="duedate-tomorrow")
                yield Button("+1 week", id="duedate-week")
            with Horizontal(id="duedate-actions"):
                yield Static(
                    f"[{C_DIM}]enter to save · esc to cancel[/]", id="duedate-hint"
                )
                yield Button("clear", id="duedate-clear")
                yield Button("set date", variant="primary", id="duedate-save")

    def on_mount(self) -> None:
        pop_in(self.query_one("#duedate-box"))
        field = self.query_one("#duedate-input", Input)
        field.focus()
        field.cursor_position = len(field.value)

    @on(Input.Submitted, "#duedate-input")
    @on(Button.Pressed, "#duedate-save")
    def _submit(self) -> None:
        self.action_submit()

    @on(Button.Pressed, "#duedate-clear")
    def _clear(self) -> None:
        self.dismiss("")

    @on(Button.Pressed, "#duedate-today")
    def _today(self) -> None:
        self.dismiss(date.today().isoformat())

    @on(Button.Pressed, "#duedate-tomorrow")
    def _tomorrow(self) -> None:
        self.dismiss((date.today() + timedelta(days=1)).isoformat())

    @on(Button.Pressed, "#duedate-week")
    def _week(self) -> None:
        self.dismiss((date.today() + timedelta(days=7)).isoformat())

    def action_submit(self) -> None:
        value = self.query_one("#duedate-input", Input).value.strip()
        if not value:
            self.dismiss("")
            return
        try:
            normalized = date.fromisoformat(value).isoformat()
        except ValueError:
            self.app.notify("use a date like 2026-09-30", severity="warning")
            self.query_one("#duedate-input", Input).focus()
            return
        self.dismiss(normalized)

    def action_cancel(self) -> None:
        self.dismiss(None)


class CommentModal(ModalScreen):
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "submit", show=False),
    ]

    """A multi-line text box: dismisses with the stripped text (possibly "")
    on ctrl+s, or None on cancel. Comments by default; the description editor
    reuses it with the current text prefilled."""

    def __init__(
        self,
        title: str,
        text: str = "",
        button: str = " comment",
        verb: str = "send",
    ) -> None:
        super().__init__()
        self._title = title
        self._text = text
        self._button = button
        self._verb = verb

    def compose(self) -> ComposeResult:
        with Vertical(id="comment-box"):
            yield Static(self._title, id="comment-title")
            yield TextArea(self._text, id="comment-input")
            with Horizontal(id="comment-actions"):
                yield Static(
                    f"[{C_DIM}]ctrl+s to {self._verb} · esc to cancel[/]",
                    id="comment-hint",
                )
                yield Button("cancel", id="comment-cancel")
                yield Button(self._button, variant="primary", id="comment-send")

    def on_mount(self) -> None:
        pop_in(self.query_one("#comment-box"))
        area = self.query_one("#comment-input", TextArea)
        area.focus()
        area.move_cursor(area.document.end)

    @on(Button.Pressed, "#comment-send")
    def _send(self) -> None:
        self.action_submit()

    @on(Button.Pressed, "#comment-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    def action_submit(self) -> None:
        self.dismiss(self.query_one("#comment-input", TextArea).text.strip())

    def action_cancel(self) -> None:
        self.dismiss(None)


class NewTicketModal(ModalScreen):
    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "submit", show=False),
    ]

    def __init__(self, heading: str) -> None:
        super().__init__()
        self._heading = heading

    def compose(self) -> ComposeResult:
        with Vertical(id="ticket-box"):
            yield Static(self._heading, id="ticket-heading")
            yield Input(placeholder="title", id="ticket-title")
            yield TextArea(id="ticket-desc")
            with Horizontal(id="ticket-actions"):
                yield Static(
                    f"[{C_DIM}]description is optional · ctrl+s to create · esc to cancel[/]",
                    id="ticket-hint",
                )
                yield Button("cancel", id="ticket-cancel")
                yield Button(" create", variant="primary", id="ticket-create")

    def on_mount(self) -> None:
        pop_in(self.query_one("#ticket-box"))
        self.query_one("#ticket-title").focus()

    @on(Input.Submitted, "#ticket-title")
    def _title_done(self) -> None:
        self.query_one("#ticket-desc").focus()

    @on(Button.Pressed, "#ticket-create")
    def _create(self) -> None:
        self.action_submit()

    @on(Button.Pressed, "#ticket-cancel")
    def _cancel(self) -> None:
        self.dismiss(None)

    def action_submit(self) -> None:
        title = self.query_one("#ticket-title", Input).value.strip()
        if not title:
            self.app.notify("a title is required", severity="warning")
            self.query_one("#ticket-title").focus()
            return
        desc = self.query_one("#ticket-desc", TextArea).text.strip()
        self.dismiss((title, desc or None))

    def action_cancel(self) -> None:
        self.dismiss(None)


# ── app ───────────────────────────────────────────────────────────────────
class OnboardModal(ModalScreen):
    """First-run setup: paste a Linear API key, validate it live, save it."""

    BINDINGS = [Binding("escape", "quit_app", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="onboard-box"):
            yield Static(
                f"[bold {C_BLUE}]\uf022  welcome to ltui[/]", id="onboard-title"
            )
            yield Static(
                f"[{C_SUB}]ltui talks to Linear with a personal API key.[/]\n\n"
                f"[{C_DIM}]1.[/] [{C_SUB}]open[/] "
                f"[@click=screen.open_keys][{C_BLUE}]linear.app/settings/api[/][/] "
                f"[{C_DIM}](click it)[/]\n"
                f"[{C_DIM}]2.[/] [{C_SUB}]create a personal API key[/]\n"
                f"[{C_DIM}]3.[/] [{C_SUB}]paste it below and hit enter[/]",
                id="onboard-body",
            )
            yield Input(placeholder="lin_api_\u2026", password=True, id="onboard-key")
            yield Static("", id="onboard-status")
            with Horizontal(id="onboard-actions"):
                yield Static(
                    f"[{C_VFAINT}]saved to ~/.config/ltui/config.toml\n"
                    f"also works: LINEAR_API_KEY env, linear-cli auth[/]",
                    id="onboard-hint",
                )
                yield Button("\uf1e6 connect", variant="primary", id="onboard-connect")

    def on_mount(self) -> None:
        pop_in(self.query_one("#onboard-box"))
        self.query_one("#onboard-key").focus()

    def action_open_keys(self) -> None:
        webbrowser.open("https://linear.app/settings/api")

    def action_quit_app(self) -> None:
        self.app.exit()

    @on(Input.Submitted, "#onboard-key")
    def _submitted(self) -> None:
        self._connect()

    @on(Button.Pressed, "#onboard-connect")
    def _pressed(self) -> None:
        self._connect()

    @work(exclusive=True, group="verify")
    async def _connect(self) -> None:
        status = self.query_one("#onboard-status", Static)
        key = self.query_one("#onboard-key", Input).value.strip()
        if not key:
            status.update(f"[{C_PEACH}]paste a key first[/]")
            return
        status.update(f"[{C_DIM}]\uf017 checking\u2026[/]")
        try:
            who = await verify_key(key)
        except Exception as e:
            status.update(f"[{C_RED}]\uf057 {escape(str(e))}[/]")
            return
        status.update(f"[{C_GREEN}]\uf058 connected \u2014 {escape(who)}[/]")
        self.dismiss(key)


class ThemeModal(ModalScreen):
    """Theme picker — highlighting a theme previews it live."""

    BINDINGS = [Binding("escape", "cancel", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="theme-box"):
            yield Static("theme \u00b7 scroll to preview", id="theme-title")
            yield NavList(id="theme-list")

    def _row(self, name: str, active: str) -> Option:
        row = Text("  ")
        row.append("\u25cf " if name == active else "\u25cb ", style=C_BLUE if name == active else C_DIM)
        row.append(name, style=C_TEXT if name == active else C_SUB)
        return Option(row, id=name)

    def on_mount(self) -> None:
        pop_in(self.query_one("#theme-box"))
        app = self.app
        self._original = app.theme
        ol = self.query_one("#theme-list", NavList)
        opts = [Option(Text(" ltui", style=f"bold {C_SUB}"), disabled=True)]
        index_of = {}
        for name in THEME_NAMES:
            index_of[name] = len(opts)
            opts.append(self._row(name, self._original))
        extra = sorted(n for n in app.available_themes if n not in THEME_NAMES)
        if extra:
            opts.append(Option(Text(" "), disabled=True))
            opts.append(Option(Text(" textual", style=f"bold {C_SUB}"), disabled=True))
            for name in extra:
                index_of[name] = len(opts)
                opts.append(self._row(name, self._original))
        ol.add_options(opts)
        ol.highlighted = index_of.get(self._original, 1)
        ol.focus()

    @on(OptionList.OptionHighlighted, "#theme-list")
    def _preview(self, event: OptionList.OptionHighlighted) -> None:
        if event.option.id:
            self.app.theme = event.option.id

    @on(OptionList.OptionSelected, "#theme-list")
    def _select(self, event: OptionList.OptionSelected) -> None:
        if event.option.id:
            self.app.theme = event.option.id
        self.dismiss(True)
        self.app._save_state()

    def action_cancel(self) -> None:
        self.app.theme = self._original
        self.dismiss(False)


class LabelsModal(ModalScreen):
    """Multi-select label editor: enter toggles, ctrl+s applies."""

    BINDINGS = [
        Binding("escape", "cancel", show=False),
        Binding("ctrl+s", "apply", show=False),
    ]

    def __init__(self, title: str, labels: list[dict], selected: set[str]) -> None:
        super().__init__()
        self._title = title
        self._labels = labels
        self._sel = set(selected)

    def compose(self) -> ComposeResult:
        with Vertical(id="labels-box"):
            yield Static(self._title, id="labels-title")
            yield NavList(id="labels-list")
            with Horizontal(id="labels-actions"):
                yield Static(
                    f"[{C_DIM}]enter toggles \u00b7 ctrl+s applies \u00b7 esc cancels[/]",
                    id="labels-hint",
                )
                yield Button("cancel", id="labels-cancel")
                yield Button("\uf00c apply", variant="primary", id="labels-apply")

    def on_mount(self) -> None:
        box = self.query_one("#labels-box")
        box.styles.width = fit_width(
            (Text(f"\uf00c  \u25cf {lb['name']}") for lb in self._labels),
            LABELS_MIN_WIDTH,
            LIST_CHROME,
        )
        pop_in(box)
        self._build()
        self.query_one("#labels-list").focus()

    def _build(self) -> None:
        ol = self.query_one("#labels-list", NavList)
        prev = ol.highlighted
        ol.clear_options()
        opts = []
        for lb in self._labels:
            row = Text(no_wrap=True, overflow="ellipsis")
            on_it = lb["id"] in self._sel
            row.append("\uf00c " if on_it else "  ", style=C_GREEN)
            if not on_it:
                row.append(" ")
            row.append("\u25cf ", style=lb.get("color") or C_DIM)
            row.append(lb["name"], style=C_TEXT if on_it else C_SUB)
            opts.append(Option(row, id=lb["id"]))
        ol.add_options(opts)
        ol.highlighted = prev if prev is not None else 0

    @on(OptionList.OptionSelected, "#labels-list")
    def _toggle(self, event: OptionList.OptionSelected) -> None:
        lid = event.option.id
        if lid in self._sel:
            self._sel.discard(lid)
        else:
            self._sel.add(lid)
        self._build()

    @on(Button.Pressed, "#labels-apply")
    def _apply_btn(self) -> None:
        self.action_apply()

    @on(Button.Pressed, "#labels-cancel")
    def _cancel_btn(self) -> None:
        self.dismiss(None)

    def action_apply(self) -> None:
        self.dismiss(sorted(self._sel))

    def action_cancel(self) -> None:
        self.dismiss(None)


class ProjectNameModal(ModalScreen):
    """One-field prompt for a new project name."""

    BINDINGS = [Binding("escape", "cancel", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="projname-box"):
            yield Static(
                f"[bold {C_SUB}]\uf07b new project[/]", id="projname-title"
            )
            yield Input(placeholder="project name", id="projname-input")
            yield Static(
                f"[{C_DIM}]enter creates \u00b7 esc cancels[/]", id="projname-hint"
            )

    def on_mount(self) -> None:
        pop_in(self.query_one("#projname-box"))
        self.query_one("#projname-input").focus()

    @on(Input.Submitted, "#projname-input")
    def _submit(self) -> None:
        name = self.query_one("#projname-input", Input).value.strip()
        if name:
            self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss(None)


class SettingsModal(ModalScreen):
    BINDINGS = [Binding("escape", "close_modal", show=False)]

    def compose(self) -> ComposeResult:
        with Vertical(id="settings-box"):
            yield Static(id="settings-profile")
            yield NavList(id="settings-list")
            yield Static(id="settings-foot")

    def on_mount(self) -> None:
        pop_in(self.query_one("#settings-box"))
        app = self.app
        profile = Text()
        profile.append(" ", style=C_BLUE)
        profile.append(getattr(app, "_viewer_name", None) or "…", style=f"bold {C_TEXT}")
        org = getattr(app, "_org", None)
        if org:
            profile.append(f"  ·  {org}", style=C_DIM)
        self.query_one("#settings-profile", Static).update(profile)
        foot = Text()
        foot.append(f"ltui {__version__}", style=C_DIM)
        foot.append("  ·  cache ~/.cache/ltui", style=C_VFAINT)
        self.query_one("#settings-foot", Static).update(foot)
        self._build()
        self.query_one("#settings-list").focus()

    def _build(self) -> None:
        app = self.app
        ol = self.query_one("#settings-list", NavList)
        prev = ol.highlighted
        ol.clear_options()
        opts: list[Option] = [
            Option(Text(" preferences", style=f"bold {C_SUB}"), disabled=True)
        ]
        mine = getattr(app, "_mine", False)
        row = Text("   ")
        row.append("● " if mine else "○ ", style=C_GREEN if mine else C_DIM)
        row.append("mine only", style=C_TEXT if mine else C_SUB)
        opts.append(Option(row, id="pref:mine"))
        hidden = getattr(app, "_hidden_states", set())
        hide_on = bool(hidden) and getattr(app, "_hide_on", True)
        row = Text("   ")
        row.append("● " if hide_on else "○ ", style=C_GREEN if hide_on else C_DIM)
        row.append("hide statuses", style=C_TEXT if hide_on else C_SUB)
        if hidden:
            # a count, not the names: a list of names wraps the modal
            row.append(f"  {len(hidden)}", style=C_DIM)
        opts.append(Option(row, id="pref:hide"))
        opts.append(Option(Text("    choose hidden statuses…", style=C_SUB), id="pref:hide-pick"))
        sidebar = not getattr(app, "_sidebar_hidden", False)
        row = Text("   ")
        row.append("● " if sidebar else "○ ", style=C_GREEN if sidebar else C_DIM)
        row.append("teams sidebar", style=C_TEXT if sidebar else C_SUB)
        opts.append(Option(row, id="pref:sidebar"))
        opts.append(Option(Text(" "), disabled=True))
        opts.append(Option(Text(" maintenance", style=f"bold {C_SUB}"), disabled=True))
        opts.append(Option(Text("    clear cache", style=C_SUB), id="cache:clear"))
        ol.add_options(opts)
        ol.highlighted = prev if prev is not None else 1

    @on(OptionList.OptionSelected)
    def _selected(self, event: OptionList.OptionSelected) -> None:
        app = self.app
        oid = event.option.id or ""
        if oid == "pref:mine":
            app.action_toggle_mine()
        elif oid == "pref:hide":
            app.action_toggle_hidden()
        elif oid == "pref:hide-pick":
            # the app opens the picker once settings is gone: a screen pushed
            # from here would report its result back to this closing modal
            self.dismiss("pick-hidden")
            return
        elif oid == "pref:sidebar":
            app.action_toggle_sidebar()
        elif oid == "cache:clear":
            count = clear_cache()
            app.notify(f" cleared {count} cached file(s)")
        self._build()

    def action_close_modal(self) -> None:
        self.dismiss(None)


def help_body(sections: list[tuple[str, list[tuple[str, str]]]]) -> Group:
    """The cheatsheet as one key/description grid per section. Every grid
    shares the key column's width, and a long description wraps within its
    own column instead of back under the keys."""
    key_w = max(cell_len(k) for _, rows in sections for k, _ in rows)
    parts = []
    for n, (section, rows) in enumerate(sections):
        heading = Text(f" {section}", style=f"bold {C_DIM}")
        parts.append(Text("\n").append_text(heading) if n else heading)
        grid = Table.grid(padding=(0, 3, 0, 0))
        grid.add_column(width=key_w + 3, no_wrap=True)  # 3 = indent
        grid.add_column(ratio=1)
        for key, desc in rows:
            grid.add_row(Text(f"   {key}", style=C_BLUE), Text(desc, style=C_SUB))
        parts.append(grid)
    return Group(*parts)


class HelpModal(ModalScreen):
    """Keybinding cheatsheet — press ? anywhere."""

    BINDINGS = [
        Binding("escape", "close_modal", show=False),
        Binding("question_mark", "close_modal", show=False),
        # screen-level binding wins over the app's q → quit while open
        Binding("q", "close_modal", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Static(id="help-title")
            with VerticalScroll(id="help-scroll"):
                yield Static(id="help-body")
            yield Static(id="help-foot")

    def on_mount(self) -> None:
        pop_in(self.query_one("#help-box"))
        title = Text()
        title.append("\uf11c ", style=C_BLUE)
        title.append("keys", style=f"bold {C_TEXT}")
        self.query_one("#help-title", Static).update(title)
        sections = help_sections(merged_keybinds(), SCRIPTS)
        self.query_one("#help-body", Static).update(help_body(sections))
        self.query_one("#help-foot", Static).update(
            Text("? · esc · q to close", style=C_VFAINT)
        )

    def action_close_modal(self) -> None:
        self.dismiss(None)


class WelcomeModal(ModalScreen):
    """One-time first-launch tour — dismissing marks the user as welcomed."""

    BINDINGS = [
        Binding("escape", "close_modal", show=False),
        Binding("enter", "close_modal", show=False),
        Binding("question_mark", "close_to_help", show=False),
    ]

    def compose(self) -> ComposeResult:
        with Vertical(id="welcome-box"):
            yield Static(
                f"[bold {C_BLUE}]\uf005  welcome to ltui[/]", id="welcome-title"
            )
            yield Static(
                f"[{C_SUB}]you're in — your issues are loading right now.[/]\n\n"
                f"[{C_BLUE}]enter[/] [{C_SUB}]opens a ticket ·[/] "
                f"[{C_BLUE}]n[/] [{C_SUB}]creates one[/]\n"
                f"[{C_BLUE}]s[/] [{C_DIM}]/[/] [{C_BLUE}]a[/] [{C_DIM}]/[/] [{C_BLUE}]c[/] "
                f"[{C_SUB}]— status, assignee, comment[/]\n"
                f"[{C_BLUE}]m[/] [{C_SUB}]shows only yours ·[/] "
                f"[{C_BLUE}]/[/] [{C_SUB}]filters the list[/]\n\n"
                f"[{C_SUB}]and[/] [{C_BLUE}]?[/] [{C_SUB}]anytime for everything else.[/]",
                id="welcome-body",
            )
            with Horizontal(id="welcome-actions"):
                yield Static(f"[{C_DIM}]esc to close[/]", id="welcome-hint")
                yield Button("got it", variant="primary", id="welcome-ok")

    def on_mount(self) -> None:
        pop_in(self.query_one("#welcome-box"))
        self.query_one("#welcome-ok").focus()

    @on(Button.Pressed, "#welcome-ok")
    def _ok(self) -> None:
        self.dismiss(None)

    def action_close_modal(self) -> None:
        self.dismiss(None)

    def action_close_to_help(self) -> None:
        app = self.app
        self.dismiss(None)
        app.call_later(app.action_help)


def native_copy_command() -> list[str] | None:
    """The local clipboard tool, or None over SSH (the remote's clipboard
    isn't the user's) or when there isn't one. Used alongside OSC 52, which
    terminals and tmux (set-clipboard external, its default) often ignore."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return None
    if sys.platform == "darwin":
        candidates = [["pbcopy"]]
    else:
        candidates = []
        if os.environ.get("WAYLAND_DISPLAY"):
            candidates.append(["wl-copy"])
        if os.environ.get("DISPLAY"):
            candidates += [["xclip", "-selection", "clipboard"],
                           ["xsel", "--clipboard", "--input"]]
    for cmd in candidates:
        if shutil.which(cmd[0]):
            return cmd
    return None


def copy_natively(text: str) -> bool:
    """Put `text` on the local clipboard with the platform's tool. False when
    there's no tool or it failed; OSC 52 is still sent either way."""
    cmd = native_copy_command()
    if cmd is None:
        return False
    try:
        # wl-copy / xclip fork to keep owning the selection; DEVNULL so they
        # don't hold a pipe open and block us
        result = subprocess.run(
            cmd, input=text.encode(), timeout=2,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def hint_markup() -> str:
    return (
        f"[@click=app.change_status][{C_BLUE}]s[/] [{C_DIM}]status[/][/]  "
        f"[@click=app.change_priority][{C_BLUE}]p[/] [{C_DIM}]priority[/][/]  "
        f"[@click=app.change_due_date][{C_BLUE}]d[/] [{C_DIM}]due[/][/]  "
        f"[@click=app.add_comment][{C_BLUE}]c[/] [{C_DIM}]comment[/][/]  "
        f"[@click=app.open_browser][{C_BLUE}]o[/] [{C_DIM}]browser[/][/]  "
        f"[@click=app.yank][{C_BLUE}]y[/] [{C_DIM}]yank[/][/]  "
        f"[@click=app.back][{C_BLUE}]esc[/] [{C_DIM}]close[/][/]"
    )


class LTUI(App):
    TITLE = "ltui"

    def copy_to_clipboard(self, text: str) -> None:
        """OSC 52 (Textual's way, and the only one that reaches the user's
        clipboard over SSH), plus the local clipboard tool when there is
        one, since tmux and some terminals drop OSC 52 from applications."""
        super().copy_to_clipboard(text)
        copy_natively(text)

    BINDINGS = build_bindings()

    CSS = f"""
    #appheader {{ height: 1; padding: 0 2; }}
    #main {{ height: 1fr; }}

    #main {{ padding: 0 1 0 0; }}
    #sidebar {{ width: 24; margin: 0 0 0 1; }}
    #main.no-sidebar {{ padding: 0 1; }}
    #main.no-sidebar #sidebar, #main.no-sidebar #split-left {{ display: none; }}
    #split-left, #split-right {{ width: 1; height: 1fr; }}
    #split-left:hover, #split-right:hover,
    #split-left.dragging, #split-right.dragging {{ background: $ltui-border; }}
    #split-right {{ display: none; }}
    #split-right.open {{ display: block; }}
    #teams {{
        height: 1fr;
        border: round $ltui-border; border-title-color: {C_SUB};
    }}
    #teams:focus {{ border: round $ltui-border-focus; border-title-color: $ltui-border-focus; }}
    #profile {{
        height: auto; padding: 0 1;
        border: round $ltui-border; border-title-color: {C_SUB};
    }}

    #centre {{
        width: 1fr;
        border: round $ltui-border;
        border-title-color: {C_TEXT}; border-subtitle-color: {C_DIM};
    }}
    #centre:focus-within {{ border: round $ltui-border-focus; }}

    #detail {{
        display: none; width: 46%; min-width: 44;
        border: round $ltui-border;
        border-title-color: $ltui-border-detail; border-subtitle-color: {C_DIM};
    }}
    #detail.open {{ display: block; }}
    #detail:focus-within {{ border: round $ltui-border-detail; }}

    OptionList {{
        background: transparent; border: none; padding: 0 1;
        scrollbar-size-vertical: 1;
    }}
    OptionList:focus {{ background: transparent; border: none; }}
    OptionList > .option-list--option-highlighted {{ background: $ltui-cursor; }}
    OptionList:focus > .option-list--option-highlighted {{ background: $ltui-cursor; }}

    CommandPalette {{ background: $ltui-overlay; }}
    CommandPalette > Vertical {{ width: 70; max-width: 85%; }}
    CommandPalette #--input {{ background: $ltui-modal-bg; }}
    CommandPalette CommandList {{ background: $ltui-modal-bg; }}

    #filter {{ display: none; height: 3; border: round $ltui-border; background: transparent; }}
    #filter.visible {{ display: block; }}
    #filter:focus {{ border: round $ltui-border-focus; }}

    #d-title {{ padding: 1 1 0 1; }}
    #d-meta {{ padding: 1 1 0 1; }}
    #d-scroll {{ height: 1fr; margin: 1 0 0 0; scrollbar-size-vertical: 1; }}
    #d-parent {{ display: none; height: auto; padding: 0 1; margin: 0 0 1 0; }}
    #d-parent.visible {{ display: block; }}
    #d-children {{ display: none; height: auto; padding: 0 1; margin: 0 0 1 0; }}
    #d-children.visible {{ display: block; }}
    #d-desc {{ background: transparent; padding: 0 1; }}
    Markdown {{ background: transparent; }}
    #d-comments-head {{ padding: 1 1 0 1; }}
    #d-comments {{ height: auto; }}
    .comment {{
        height: auto; border-left: thick {C_VFAINT};
        padding: 0 1; margin: 1 1 0 1;
    }}
    .comment-meta {{ height: auto; }}
    .comment Markdown {{ padding: 0; margin: 0; }}
    #d-hint {{ height: 1; padding: 0 1; margin: 1 0 0 0; }}

    PickerModal {{ align: center middle; background: $ltui-overlay; }}
    #picker-box {{
        width: 44; max-width: 80%; height: auto; max-height: 80%;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 1;
    }}
    #picker-title {{ padding: 0 1 1 1; color: {C_SUB}; text-style: bold; }}
    #picker-list {{ height: auto; max-height: 14; }}
    #picker-search {{
        display: none; height: 3; margin: 0 0 1 0;
        border: round $ltui-border; background: transparent;
    }}
    #picker-search.visible {{ display: block; }}
    #picker-search:focus {{ border: round $ltui-border-focus; }}

    DueDateModal {{ align: center middle; background: $ltui-overlay; }}
    #duedate-box {{
        width: 60; max-width: 90%; height: auto;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #duedate-title {{ color: {C_SUB}; text-style: bold; padding: 0 0 1 0; }}
    #duedate-input {{ border: round {C_VFAINT}; background: transparent; }}
    #duedate-input:focus {{ border: round {C_FAINT}; }}
    #duedate-presets {{ height: 3; margin: 1 0 0 0; }}
    /* a Button's default min-width is wider than a third of the box, and an fr
       child that cannot shrink to its share takes the whole row instead — which
       pushed tomorrow and +1 week past the edge, where they were clipped */
    #duedate-presets Button {{ width: 1fr; min-width: 0; margin: 0 1 0 0; }}
    #duedate-actions {{ height: 3; margin: 1 0 0 0; }}
    #duedate-hint {{ width: 1fr; padding: 1 0; }}
    #duedate-actions Button {{ margin: 0 0 0 1; min-width: 9; }}

    CommentModal {{ align: center middle; background: $ltui-overlay; }}
    LabelsModal {{ align: center middle; background: $ltui-overlay; }}
    #labels-box {{
        width: 46; max-width: 80%; height: auto; max-height: 80%;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 1;
    }}
    #labels-title {{ padding: 0 1 1 1; color: {C_SUB}; text-style: bold; }}
    #labels-list {{ height: auto; max-height: 14; }}
    #labels-actions {{ height: 3; margin: 1 0 0 0; }}
    #labels-hint {{ width: 1fr; padding: 1 1; }}
    #labels-actions Button {{ margin: 0 0 0 1; min-width: 9; }}

    ProjectNameModal {{ align: center middle; background: $ltui-overlay; }}
    #projname-box {{
        width: 52; max-width: 90%; height: auto;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #projname-title {{ padding: 0 0 1 0; }}
    #projname-input {{ border: round {C_VFAINT}; background: transparent; }}
    #projname-input:focus {{ border: round {C_FAINT}; }}
    #projname-hint {{ padding: 1 0 0 0; }}

    #comment-box {{
        width: 72; max-width: 90%; height: 20;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #comment-title {{ color: {C_SUB}; text-style: bold; padding: 0 0 1 0; }}
    #comment-input {{ height: 1fr; border: round {C_VFAINT}; background: transparent; }}
    #comment-input:focus {{ border: round {C_FAINT}; }}
    #comment-actions {{ height: 3; margin: 1 0 0 0; }}
    #comment-hint {{ width: 1fr; padding: 1 0; }}
    #comment-actions Button {{ margin: 0 0 0 2; min-width: 10; }}

    NewTicketModal {{ align: center middle; background: $ltui-overlay; }}
    #ticket-box {{
        width: 72; max-width: 90%; height: 24;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #ticket-heading {{ color: {C_SUB}; text-style: bold; padding: 0 0 1 0; }}
    #ticket-title {{ border: round {C_VFAINT}; background: transparent; }}
    #ticket-title:focus {{ border: round {C_FAINT}; }}
    #ticket-desc {{ height: 1fr; margin: 1 0 0 0; border: round {C_VFAINT}; background: transparent; }}
    #ticket-desc:focus {{ border: round {C_FAINT}; }}
    #ticket-actions {{ height: 3; margin: 1 0 0 0; }}
    #ticket-hint {{ width: 1fr; padding: 1 0; }}
    #ticket-actions Button {{ margin: 0 0 0 2; min-width: 10; }}

    OnboardModal {{ align: center middle; background: $ltui-overlay; }}
    #onboard-box {{
        width: 62; max-width: 90%; height: auto;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #onboard-title {{ padding: 0 0 1 0; }}
    #onboard-body {{ padding: 0 0 1 0; }}
    #onboard-key {{ border: round {C_VFAINT}; background: transparent; }}
    #onboard-key:focus {{ border: round {C_FAINT}; }}
    #onboard-status {{ height: 1; padding: 0 1; margin: 1 0 0 0; }}
    #onboard-actions {{ height: 3; margin: 1 0 0 0; }}
    #onboard-hint {{ width: 1fr; }}
    #onboard-actions Button {{ margin: 0 0 0 2; min-width: 12; }}

    ThemeModal {{ align: center middle; background: $ltui-overlay; }}
    #theme-box {{
        width: 40; max-width: 90%; height: auto; max-height: 85%;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 1;
    }}
    #theme-title {{ padding: 0 1 1 1; color: {C_SUB}; text-style: bold; }}
    #theme-list {{ height: auto; max-height: 18; }}

    SettingsModal {{ align: center middle; background: $ltui-overlay; }}
    #settings-box {{
        width: 42; max-width: 90%; height: auto; max-height: 85%;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 1;
    }}
    #settings-profile {{ padding: 0 1 1 1; }}
    #settings-list {{ height: auto; max-height: 16; }}
    #settings-foot {{ padding: 1 1 0 1; }}

    HelpModal {{ align: center middle; background: $ltui-overlay; }}
    #help-box {{
        width: 84; max-width: 90%; height: auto; max-height: 90%;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #help-title {{ padding: 0 1 1 1; }}
    #help-scroll {{ height: auto; max-height: 70vh; }}
    #help-body {{ height: auto; }}
    #help-foot {{ padding: 1 1 0 1; }}

    WelcomeModal {{ align: center middle; background: $ltui-overlay; }}
    #welcome-box {{
        width: 56; max-width: 90%; height: auto;
        background: $ltui-modal-bg; border: round $ltui-border-focus; padding: 1 2;
    }}
    #welcome-title {{ padding: 0 0 1 0; }}
    #welcome-body {{ padding: 0 0 1 0; }}
    #welcome-actions {{ height: 3; }}
    #welcome-hint {{ width: 1fr; padding: 1 0; }}
    #welcome-actions Button {{ margin: 0 0 0 2; min-width: 10; }}
    """

    def __init__(self) -> None:
        super().__init__()
        self.client: httpx.AsyncClient | None = None
        self._teams: list[dict] = []
        self._issues: list[dict] = []
        self._states: list[dict] = []
        self._members: dict[str, list] = {}
        self._team_labels: dict[str, list] = {}
        self._team_projects: dict[str, list] = {}
        self._team: dict | None = None
        self._viewer_id: str | None = None
        self._viewer_name: str | None = None
        self._boot_data: dict | None = None
        self._org: str | None = None
        self._mine = load_state().get("mine", False)
        self._sidebar_hidden = bool(load_state().get("sidebar_hidden", False))
        self._group_by = load_state().get("group_by", "status")
        if self._group_by not in GROUP_MODES:
            self._group_by = "status"
        self._sort_by = load_state().get("sort_by", "recent")
        if self._sort_by not in SORT_MODES:
            self._sort_by = "recent"
        saved = load_state()
        # lower-cased status names; _hide_on lets h show them again without
        # forgetting the choice
        self._hidden_states: set[str] = {
            n.lower() for n in saved.get("hidden_states", []) if isinstance(n, str)
        }
        self._hide_on: bool = saved.get("hide_states", True) is not False
        self._filter = ""
        self._project_filter: str | None = None  # project id, "" = no-project
        self._detail_issue: dict | None = None
        self._wave_pos = -1
        self._wave_rest = 0
        self._refreshing = False
        self._spin_frame = 0
        self._opt_index: dict[str, int] = {}
        self._issue_by_id: dict[str, dict] = {}
        # workflow states keyed by team id. On a single-team board this is just
        # that team; on the all-teams board it is how a mutation gets back from
        # a merged status group to the real, team-scoped state id.
        self._states_by_team: dict[str, list[dict]] = {}
        self._initiatives: list[dict] | None = None  # None = never fetched
        self._init_of_project: dict[str, dict] = {}

    def _on_theme_changed(self, _theme) -> None:
        # ansi-background themes (clear, ansi-dark, …) need ansi_color mode
        # so default-color codes pass through and the terminal bg shows
        set_palette(self.theme == "system")
        self.ansi_color = self._theme_is_ansi()
        if self._boot_data is not None:
            self._render_boot(self._boot_data)
        self._update_profile()
        try:
            self.query_one("#d-hint", Static).update(hint_markup())
        except Exception:
            pass
        if self._issues:
            self.render_issues()
        if self._detail_issue is not None:
            self.query_one("#d-title", Static).update(
                Text(self._detail_issue["title"], style=f"bold {C_TEXT}")
            )
            self._update_detail_meta(self._detail_issue)
        # persist every path (t, palette, picker) but not mid-preview;
        # ThemeModal commits or reverts on close
        if not isinstance(self.screen, ThemeModal):
            self._save_state()

    def _theme_is_ansi(self) -> bool:
        theme = self.available_themes.get(self.theme)
        if theme is None or theme.background is None:
            return False
        try:
            return TColor.parse(theme.background).ansi is not None
        except Exception:
            return False

    def get_css_variables(self) -> dict[str, str]:
        # ltui-* variables must exist even before our themes are registered
        # (the stylesheet is parsed while the default textual theme is active)
        variables = super().get_css_variables()
        theme = next((t for t in THEMES if t.name == self.theme), THEMES[0])
        for name, value in theme.variables.items():
            variables.setdefault(name, value)
        return variables

    # ── layout ────────────────────────────────────────────────────────
    def compose(self) -> ComposeResult:
        yield Static(id="appheader")
        with Horizontal(id="main"):
            with Vertical(id="sidebar"):
                yield NavList(id="teams")
                yield Static(id="profile")
            yield Splitter("#sidebar", min_width=16, max_width=44, id="split-left")
            with Vertical(id="centre"):
                yield FilterInput(placeholder=" filter issues…", id="filter")
                yield NavList(id="issues")
            yield Splitter("#detail", invert=True, min_width=34, id="split-right")
            with Vertical(id="detail"):
                yield Static(id="d-title")
                yield Static(id="d-meta")
                with DetailScroll(id="d-scroll"):
                    yield Static(id="d-parent")
                    yield Vertical(id="d-children")
                    yield Markdown(id="d-desc")
                    yield Static(id="d-comments-head")
                    yield Vertical(id="d-comments")
                yield Static(hint_markup(), id="d-hint")
        yield Footer()

    def on_mount(self) -> None:
        for t in THEMES:
            self.register_theme(t)
        self.theme_changed_signal.subscribe(self, self._on_theme_changed)
        saved = load_state().get("theme")
        self.theme = saved if saved in self.available_themes else THEME_NAMES[0]
        self.ansi_color = self._theme_is_ansi()
        layout = load_state()
        if w := layout.get("sidebar_w"):
            self.query_one("#sidebar").styles.width = int(w)
        if w := layout.get("detail_w"):
            self.query_one("#detail").styles.width = int(w)
        self.query_one("#main").set_class(self._sidebar_hidden, "no-sidebar")
        self.query_one("#teams").border_title = " teams "
        self.query_one("#profile").border_title = " you "
        self.query_one("#centre").border_title = " issues "
        self._update_profile()
        self.set_interval(FX_TICK, self._tick_fx)
        self.query_one("#issues").focus()
        for warning in SCRIPT_WARNINGS:
            self.notify(warning, severity="warning", timeout=10)
        try:
            key = load_api_key()
        except Exception:
            def connected(new_key: str | None) -> None:
                if not new_key:
                    return
                try:
                    save_api_key(new_key)
                except Exception as e:
                    self.notify(f"couldn't save key: {e}", severity="error")
                self._start(new_key)

            self.push_screen(OnboardModal(), connected)
            return
        self._start(key)

    def _start(self, key: str) -> None:
        self.client = httpx.AsyncClient(
            headers={"Authorization": key, "Content-Type": "application/json"},
            timeout=20,
        )
        # render instantly from cache, then refresh live data concurrently
        scope = None
        if boot_cache := read_cache("boot"):
            self._render_boot(boot_cache)
            last_id = load_state().get("team_id")
            scope = next(
                (t for t in self._sidebar_scopes() if t["id"] == last_id), None
            )
        if scope is not None:
            idx = self._scope_index(scope["id"])
            if idx is not None:
                self.query_one("#teams", NavList).highlighted = idx
            self._load_scope(scope)
        if init_cache := read_cache("initiatives"):
            self._set_initiatives(init_cache["initiatives"])
        self.boot(pick_team=scope is None)
        refresh_s = CONFIG_OPTIONS.get("auto_refresh_seconds", AUTO_REFRESH_SECONDS)
        if isinstance(refresh_s, (int, float)) and refresh_s > 0:
            self.set_interval(refresh_s, self._auto_refresh_board)
        # one-time tour; _start may run inside OnboardModal's dismiss callback
        # (screen still popping), so defer the push a tick
        if not load_state().get("welcomed"):
            self.call_later(self._show_welcome)

    def _show_welcome(self) -> None:
        def done(_: object | None) -> None:
            data = load_state()
            data["welcomed"] = True
            save_state(data)

        self.push_screen(WelcomeModal(), done)

    # ── api ───────────────────────────────────────────────────────────
    async def gql(self, query: str, variables: dict | None = None) -> dict:
        resp = await self.client.post(
            API_URL, json={"query": query, "variables": variables or {}}
        )
        data = resp.json()
        if data.get("errors"):
            raise RuntimeError(data["errors"][0].get("message", "GraphQL error"))
        return data["data"]

    # ── workers ───────────────────────────────────────────────────────
    def _sidebar_scopes(self) -> list[dict]:
        """Everything selectable in the teams pane, in display order.

        The all-teams row leads the list, and only exists when there is more
        than one team for it to span — otherwise it would just be a second name
        for the same board.
        """
        if len(self._teams) > 1:
            return [ALL_TEAMS, *self._teams]
        return list(self._teams)

    def _scope_index(self, scope_id: str) -> int | None:
        return next(
            (n for n, t in enumerate(self._sidebar_scopes()) if t["id"] == scope_id),
            None,
        )

    def _load_scope(self, scope: dict) -> None:
        if scope["id"] == ALL_TEAMS_ID:
            self.load_all_teams()
        else:
            self.load_team(scope)

    def _render_boot(self, data: dict) -> None:
        self._boot_data = data
        self._teams = data["teams"]["nodes"]
        self._viewer_id = data["viewer"]["id"]
        self._viewer_name = data["viewer"]["displayName"]
        self._org = data["organization"]["name"]
        self._update_profile()
        self._update_header()

        teams_list = self.query_one("#teams", NavList)
        teams_list.clear_options()
        for t in self._sidebar_scopes():
            row = Text()
            if t["id"] == ALL_TEAMS_ID:
                row.append("\uf03a ", style=C_LAV)
                row.append(t["name"], style=C_TEXT)
                row.append(f"  {len(self._teams)}", style=C_DIM)
            else:
                row.append("● ", style=t.get("color") or C_BLUE)
                row.append(t["name"], style=C_TEXT)
                row.append(f"  {t['key']}", style=C_DIM)
            teams_list.add_option(Option(row, id=t["id"]))
        if self._team is not None:
            idx = self._scope_index(self._team["id"])
            if idx is not None:
                teams_list.highlighted = idx

    @work(exclusive=True, group="boot")
    async def boot(self, pick_team: bool = True) -> None:
        issues_list = self.query_one("#issues", NavList)
        if pick_team:
            issues_list.loading = True
        try:
            data = await self.gql(QL_BOOT)
        except Exception as e:
            if pick_team:
                issues_list.loading = False
            self.notify(f"linear: {e}", severity="error", timeout=10)
            return
        self._render_boot(data)
        write_cache("boot", data)
        self.load_initiatives(rerender=True)
        if not pick_team:
            return
        if self._team is not None:
            # a cold boot has no cache to render from, so the board the user
            # picks while this query is in flight arrives first — don't drag
            # them back to the remembered one (both loaders share the exclusive
            # "issues" worker group, so doing so would cancel theirs)
            return
        last = load_state().get("team_id")
        scopes = self._sidebar_scopes()
        scope = next((t for t in scopes if t["id"] == last), None) or (
            self._teams[0] if self._teams else None
        )
        if scope is None:
            issues_list.loading = False
            self.notify("no teams found", severity="warning")
            return
        idx = self._scope_index(scope["id"])
        if idx is not None:
            self.query_one("#teams", NavList).highlighted = idx
        self._load_scope(scope)

    def _save_layout(self, reset: str | None = None) -> None:
        data = load_state()
        if reset == "#sidebar":
            data.pop("sidebar_w", None)
        elif not self._sidebar_hidden:
            # a hidden sidebar measures 0 wide — keep the width it reopens at
            data["sidebar_w"] = self.query_one("#sidebar").outer_size.width
        detail = self.query_one("#detail")
        if reset == "#detail":
            data.pop("detail_w", None)
        elif detail.has_class("open"):
            data["detail_w"] = detail.outer_size.width
        save_state(data)

    def _save_state(self) -> None:
        data = load_state()
        if self._team is not None:
            data["team_id"] = self._team["id"]
        data["mine"] = self._mine
        data["sidebar_hidden"] = self._sidebar_hidden
        data["theme"] = self.theme
        data["group_by"] = self._group_by
        data["sort_by"] = self._sort_by
        data["hidden_states"] = sorted(self._hidden_states)
        data["hide_states"] = self._hide_on
        save_state(data)

    @property
    def _all_teams(self) -> bool:
        return self._team is not None and self._team["id"] == ALL_TEAMS_ID

    def _scope_id(self) -> str | None:
        """Which board is on screen — a team id, or ALL_TEAMS_ID.

        Workers that await compare this before and after to notice the user
        moving to another board mid-fetch.
        """
        return None if self._team is None else self._team["id"]

    def _team_of(self, issue: dict | None) -> dict | None:
        """The team an issue belongs to.

        On a single-team board that is always the selected team; on the
        all-teams board it has to come off the issue itself. Caches written
        before issues carried a team fall back to the selected team, which is
        correct everywhere except the all-teams board (where it returns None
        rather than the ALL pseudo-team, so callers can refuse politely).
        """
        team = (issue or {}).get("team")
        if team and team.get("id"):
            return team
        return None if self._all_teams else self._team

    def _states_for(self, issue: dict | None) -> list[dict]:
        """The workflow states of the issue's own team.

        Linear scopes states to a team, so the merged list the all-teams board
        renders from can never be handed to a mutation.
        """
        team = self._team_of(issue)
        if team is None:
            return []
        return self._states_by_team.get(team["id"], self._states)

    def _write_team_cache(self) -> None:
        if self._team is None:
            return
        if self._all_teams:
            # the all-teams board owns no cache file of its own; it is assembled
            # from the per-team ones, so an optimistic edit is written back into
            # whichever team's cache the issue actually came from
            by_team: dict[str, list[dict]] = {}
            for i in self._issues:
                team = i.get("team") or {}
                if team.get("id"):
                    by_team.setdefault(team["id"], []).append(i)
            for team_id, issues in by_team.items():
                states = self._states_by_team.get(team_id)
                if states:
                    write_cache(f"team-{team_id}", {"issues": issues, "states": states})
            return
        write_cache(
            f"team-{self._team['id']}",
            {"issues": self._issues, "states": self._states},
        )

    def _set_issues(self, issues: list[dict], states: list[dict]) -> None:
        self._issues = issues
        self._states = states
        self._issue_by_id = {i["id"]: i for i in issues}
        if self._team is not None and not self._all_teams:
            self._states_by_team[self._team["id"]] = states

    def _set_initiatives(self, nodes: list[dict]) -> None:
        self._initiatives = sorted(nodes, key=initiative_sort_key)
        # a project can hang off more than one initiative; grouping needs one
        # bucket per issue, so the initiative that sorts first wins and the
        # choice stays stable between renders
        self._init_of_project = {}
        for init in self._initiatives:
            for proj in (init.get("projects") or {}).get("nodes") or []:
                self._init_of_project.setdefault(proj["id"], init)

    @work(exclusive=True, group="initiatives")
    async def load_initiatives(self, rerender: bool = False) -> None:
        try:
            data = await self.gql(QL_INITIATIVES)
        except Exception as e:
            if self._initiatives is None:
                self._initiatives = []  # don't retry-storm a workspace without them
            self.notify(f"initiatives: {e}", severity="warning", timeout=6)
            return
        nodes = data["initiatives"]["nodes"]
        self._set_initiatives(nodes)
        write_cache("initiatives", {"initiatives": nodes})
        if rerender and self._group_by == "initiative":
            self.render_issues()

    @work(exclusive=True, group="issues")
    async def load_team(self, team: dict) -> None:
        self._team = team
        centre = self.query_one("#centre")
        centre.border_title = f" {team['key']} · {team['name']} "
        centre.border_subtitle = ""
        issues_list = self.query_one("#issues", NavList)
        cached = read_cache(f"team-{team['id']}")
        if cached:
            self._set_issues(cached["issues"], cached["states"])
            self.render_issues()
            centre.border_subtitle = f" {len(self._issues)} · ↻ refreshing "
            self._refreshing = True
        else:
            issues_list.loading = True
        self._save_state()
        try:
            issues, states, truncated = await fetch_team_issues(self.gql, team["id"])
        except Exception as e:
            issues_list.loading = False
            self._refreshing = False
            self.notify(f"linear: {e}", severity="error", timeout=10)
            return
        if self._team is None or self._team["id"] != team["id"]:
            self._refreshing = False
            return  # user switched teams while refreshing
        self._set_issues(issues, states)
        if truncated:
            self._notify_truncated([team["key"]])
        issues_list.loading = False
        self._refreshing = False
        write_cache(
            f"team-{team['id']}",
            {"issues": self._issues, "states": self._states},
        )
        self.render_issues()
        # a cold load covers the list with a loading overlay, which kicks
        # focus over to the sidebar — pull it back once rows exist
        if not cached and self._detail_issue is None:
            focused = self.focused
            if focused is None or focused.id == "teams":
                issues_list.focus()
        if self._detail_issue is not None:
            fresh = self._issue_by_id.get(self._detail_issue["id"])
            if fresh is not None:
                self._detail_issue = fresh
                self._update_detail_meta(fresh)

    def _notify_truncated(self, team_keys: list[str]) -> None:
        self.notify(
            f"{', '.join(team_keys)}: showing the {MAX_OPEN_ISSUES} most recently "
            "updated open tickets",
            severity="warning", timeout=8,
        )

    @staticmethod
    def _stamp_team(issues: list[dict], team: dict) -> list[dict]:
        # caches written before issues carried a team still need one, and the
        # all-teams board is the only place the answer isn't implicit
        slim = {"id": team["id"], "name": team["name"], "key": team["key"],
                "color": team.get("color")}
        for i in issues:
            if not (i.get("team") or {}).get("id"):
                i["team"] = slim
        return issues

    @staticmethod
    def _merge_states(per_team: dict[str, list[dict]]) -> list[dict]:
        """One status row per (type, name) across every team.

        Keeps the earliest position so the merged board orders its groups the
        way the busiest team does. The returned dicts keep a real state id, but
        only ever as a rendering detail — mutations go through _states_for.
        """
        merged: dict[str, dict] = {}
        for states in per_team.values():
            for s in states:
                key = state_group_key(s, True)
                prev = merged.get(key)
                if prev is None or (s["position"] or 0) < (prev["position"] or 0):
                    merged[key] = s
        return sorted(merged.values(), key=state_sort_key)

    @work(exclusive=True, group="issues")
    async def load_all_teams(self) -> None:
        """Every team's board in one list.

        Fans the per-team fetch out concurrently rather than using Linear's
        workspace-wide issues query: it costs the same wall-clock, keeps each
        team's own open-issue paging and closed-issue budget, and keeps the
        per-team disk caches — and the team-scoped workflow states that
        mutations need — intact.
        """
        self._team = ALL_TEAMS
        teams = list(self._teams)
        centre = self.query_one("#centre")
        centre.border_title = f" ALL · {len(teams)} teams "
        centre.border_subtitle = ""
        issues_list = self.query_one("#issues", NavList)

        cached_states: dict[str, list[dict]] = {}
        cached_issues: list[dict] = []
        for t in teams:
            cached = read_cache(f"team-{t['id']}")
            if cached:
                cached_issues += self._stamp_team(cached["issues"], t)
                cached_states[t["id"]] = cached["states"]
        if cached_issues:
            self._states_by_team.update(cached_states)
            self._set_issues(cached_issues, self._merge_states(cached_states))
            self.render_issues()
            centre.border_subtitle = f" {len(self._issues)} · ↻ refreshing "
            self._refreshing = True
        else:
            issues_list.loading = True
        self._save_state()

        results = await asyncio.gather(
            *(fetch_team_issues(self.gql, t["id"]) for t in teams),
            return_exceptions=True,
        )
        if not self._all_teams:
            self._refreshing = False
            return  # user left the all-teams board while it was refreshing

        issues: list[dict] = []
        per_team: dict[str, list[dict]] = {}
        failed: list[str] = []
        truncated: list[str] = []
        for t, result in zip(teams, results):
            if isinstance(result, BaseException):
                failed.append(t["key"])
                # keep whatever that team last had rather than dropping it
                if t["id"] in self._states_by_team:
                    per_team[t["id"]] = self._states_by_team[t["id"]]
                    issues += [i for i in cached_issues
                               if (i.get("team") or {}).get("id") == t["id"]]
                continue
            team_issues, team_states, cut = result
            if cut:
                truncated.append(t["key"])
            issues += self._stamp_team(team_issues, t)
            per_team[t["id"]] = team_states
            write_cache(f"team-{t['id']}", {"issues": team_issues, "states": team_states})

        issues_list.loading = False
        self._refreshing = False
        if failed and len(failed) == len(teams):
            self.notify("linear: could not load any team", severity="error", timeout=10)
            return
        if failed:
            self.notify(f"linear: {', '.join(failed)} failed to refresh",
                        severity="warning", timeout=8)
        if truncated:
            self._notify_truncated(truncated)
        self._states_by_team.update(per_team)
        self._set_issues(issues, self._merge_states(per_team))
        self.render_issues()
        if not cached_issues and self._detail_issue is None:
            focused = self.focused
            if focused is None or focused.id == "teams":
                issues_list.focus()
        if self._detail_issue is not None:
            fresh = self._issue_by_id.get(self._detail_issue["id"])
            if fresh is not None:
                self._detail_issue = fresh
                self._update_detail_meta(fresh)

    # NOT named _auto_refresh: textual's DOMNode owns that instance attribute
    # (backing field of the auto_refresh property) and would shadow the method
    def _auto_refresh_board(self) -> None:
        # silent background re-sync — load_team's cache-render + exclusive
        # "issues" worker group makes this a quiet swap that preserves the
        # highlight and the open detail panel. Skip whenever it could
        # interrupt the user (modal open) or race a pending mutation.
        if self.client is None or self._team is None:
            return
        if isinstance(self.screen, ModalScreen):
            return
        if any(
            w.group == "mutate" and w.state == WorkerState.RUNNING
            for w in self.workers
        ):
            return
        if self._all_teams:
            self.load_all_teams()
        else:
            self.load_team(self._team)

    @work(exclusive=True, group="detail")
    async def load_comments(self, issue: dict) -> None:
        box = self.query_one("#d-comments", Vertical)
        head = self.query_one("#d-comments-head", Static)
        parent_w = self.query_one("#d-parent", Static)
        cbox = self.query_one("#d-children", Vertical)
        parent_w.update("")
        parent_w.remove_class("visible")
        cbox.remove_class("visible")
        await cbox.remove_children()
        await box.remove_children()
        head.update(Text(" comments · loading…", style=C_DIM))
        try:
            data = await self.gql(QL_COMMENTS, {"id": issue["id"]})
        except Exception as e:
            head.update(Text(f" comments · failed: {e}", style=C_RED))
            return
        if self._detail_issue is None or self._detail_issue["id"] != issue["id"]:
            return
        # parent + sub-issues context (old caches / demo stubs lack the keys)
        parent = data["issue"].get("parent")
        if parent:
            line = Text(no_wrap=True, overflow="ellipsis")
            line.append("\uf148 parent ", style=C_DIM)
            line.append(parent["identifier"], style=C_SUB)
            p_title = (parent.get("title") or "").strip()
            if len(p_title) > 60:
                p_title = p_title[:59] + "…"
            if p_title:
                line.append(f" — {p_title}", style=C_DIM)
            parent_w.update(line)
            parent_w.add_class("visible")
        children = (data["issue"].get("children") or {}).get("nodes") or []
        if children:
            done = sum(
                1 for ch in children
                if ch["state"]["type"] in ("completed", "canceled")
            )
            chead = Text("\uf0e8 ", style=C_MAUVE)
            chead.append(f"sub-issues · {done}/{len(children)}", style=f"bold {C_SUB}")
            await cbox.mount(Static(chead))
            for ch in children:
                st = ch["state"]
                row = Text(no_wrap=True, overflow="ellipsis")
                row.append(f"{state_icon(st)} ", style=st["color"] or C_SUB)
                row.append(ch["identifier"], style=C_DIM)
                c_title = ch["title"]
                if len(c_title) > 60:
                    c_title = c_title[:59] + "…"
                row.append(f" {c_title}", style=C_TEXT)
                await cbox.mount(Static(row))
            cbox.add_class("visible")
        comments = sorted(
            data["issue"]["comments"]["nodes"], key=lambda c: c["createdAt"]
        )
        head_text = Text(" ", style=C_MAUVE)
        head_text.append(f" comments · {len(comments)}", style=f"bold {C_SUB}")
        head.update(head_text)
        if not comments:
            await box.mount(Static(Text("   nothing here yet", style=C_DIM)))
            return
        for c in comments:
            author = (c.get("user") or {}).get("displayName") or (
                c.get("botActor") or {}
            ).get("name") or "unknown"
            meta = Text()
            meta.append("● ", style=C_MAUVE)
            meta.append(author, style=f"bold {C_TEXT}")
            meta.append(f"  {rel_time(c['createdAt'])} ago", style=C_DIM)
            wrap = Vertical(classes="comment")
            await box.mount(wrap)
            await wrap.mount(Static(meta, classes="comment-meta"))
            await wrap.mount(Markdown(c["body"] or ""))

    @work(group="mutate")
    async def apply_status(self, issue: dict, state_id: str) -> None:
        try:
            data = await self.gql(M_STATE, {"id": issue["id"], "stateId": state_id})
            new_state = data["issueUpdate"]["issue"]["state"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        issue["state"] = new_state
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        self.notify(f" {issue['identifier']} → {new_state['name']}")

    @work(group="mutate")
    async def apply_priority(self, issue: dict, p: int) -> None:
        try:
            await self.gql(M_PRIORITY, {"id": issue["id"], "p": p})
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        issue["priority"] = p
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        self.notify(f" {issue['identifier']} → {priority_name(p)}")

    @work(group="mutate")
    async def apply_due_date(self, issue: dict, due_date: str | None) -> None:
        try:
            data = await self.gql(
                M_DUE_DATE, {"id": issue["id"], "dueDate": due_date}
            )
            issue["dueDate"] = data["issueUpdate"]["issue"]["dueDate"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        label = due_date_label(due_date) if due_date else "no due date"
        self.notify(f"\uf133 {issue['identifier']} → {label}")

    @work(group="mutate")
    async def apply_assignee(self, issue: dict, assignee_id: str | None) -> None:
        try:
            data = await self.gql(
                M_ASSIGN, {"id": issue["id"], "assigneeId": assignee_id}
            )
            new_assignee = data["issueUpdate"]["issue"]["assignee"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        issue["assignee"] = new_assignee
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        name = (new_assignee or {}).get("displayName") or "unassigned"
        self.notify(f"\uf007 {issue['identifier']} → {name}")

    @work(group="mutate")
    async def create_issue(self, team: dict, title: str, desc: str | None) -> None:
        try:
            data = await self.gql(
                M_CREATE, {"teamId": team["id"], "title": title, "desc": desc}
            )
            issue = data["issueCreate"]["issue"]
        except Exception as e:
            self.notify(f"create failed: {e}", severity="error")
            return
        if self._team is None or self._team["id"] != team["id"]:
            self.notify(f" created {issue['identifier']}")
            return
        self._issues.insert(0, issue)
        self._issue_by_id[issue["id"]] = issue
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        self.notify(f" created {issue['identifier']}")

    @work(group="mutate")
    async def submit_comment(self, issue: dict, body: str) -> None:
        try:
            await self.gql(M_COMMENT, {"id": issue["id"], "body": body})
        except Exception as e:
            self.notify(f"comment failed: {e}", severity="error")
            return
        self.notify(f" comment added to {issue['identifier']}")
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self.load_comments(issue)

    @work(group="mutate")
    async def apply_description(self, issue: dict, description: str) -> None:
        try:
            data = await self.gql(
                M_DESCRIPTION, {"id": issue["id"], "description": description}
            )
            updated = data["issueUpdate"]["issue"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        issue["description"] = updated.get("description") or ""
        if updated.get("updatedAt"):
            issue["updatedAt"] = updated["updatedAt"]
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self.query_one("#d-desc", Markdown).update(
                issue["description"] or "*no description*"
            )
            self._update_detail_meta(issue)
        self.notify(f" {issue['identifier']} description updated")

    # ── rendering ─────────────────────────────────────────────────────
    def render_issues(self, keep: str | None = None) -> None:
        ol = self.query_one("#issues", NavList)
        if keep is None:
            prev = ol.highlighted
            if prev is not None:
                opt = ol.get_option_at_index(prev)
                keep = opt.id if opt else None

        width = max(ol.content_size.width - 2, 40)
        flt = self._filter.lower()
        issues = self._issues
        hidden_count = 0
        if self._hide_on and self._hidden_states:
            kept = [i for i in issues if not hide_state(i, self._hidden_states)]
            hidden_count = len(issues) - len(kept)
            issues = kept
        if self._mine and self._viewer_id:
            issues = [
                i
                for i in issues
                if (i.get("assignee") or {}).get("id") == self._viewer_id
            ]
        if self._project_filter is not None:
            issues = [
                i
                for i in issues
                if (i.get("project") or {}).get("id", "") == self._project_filter
            ]
        if flt:
            issues = [
                i
                for i in issues
                if flt
                in (
                    i["title"]
                    + " "
                    + i["identifier"]
                    + " "
                    + ((i.get("assignee") or {}).get("displayName") or "")
                ).lower()
            ]

        def mine_first(i: dict):
            is_mine = (i.get("assignee") or {}).get("id") == self._viewer_id
            return (0 if is_mine else 1, *issue_sort_key(i, self._sort_by))

        def in_group_key(i: dict):
            # inside a project / initiative keep the status order, then
            # mine-first + recency. Sorting by priority puts priority ahead of
            # status, otherwise it would only reorder tickets sharing a status
            key = (state_sort_key(i["state"]), *mine_first(i))
            if self._sort_by == "priority":
                return (priority_rank(i.get("priority")), *key)
            return key

        if self._group_by == "project":
            by_proj: dict[str, list[dict]] = {}
            proj_of: dict[str, dict] = {}
            for i in issues:
                p = i.get("project") or {"id": "", "name": "no project", "color": None}
                by_proj.setdefault(p["id"], []).append(i)
                proj_of[p["id"]] = p
            # biggest projects first, the no-project bucket last
            ordered_groups = sorted(
                proj_of.values(),
                key=lambda p: (p["id"] == "", -len(by_proj[p["id"]])),
            )
            groups = [
                (self._project_header_row(p, len(by_proj[p["id"]]), width),
                 sorted(by_proj[p["id"]], key=in_group_key))
                for p in ordered_groups
            ]
        elif self._group_by == "initiative":
            # issues reach an initiative through their project, so anything
            # without a project — or in a project no initiative claims — lands
            # in the same trailing bucket
            by_init: dict[str, list[dict]] = {}
            init_of: dict[str, dict] = {}
            for i in issues:
                pid = (i.get("project") or {}).get("id")
                init = self._init_of_project.get(pid) if pid else None
                init = init or {"id": "", "name": "no initiative", "color": None}
                by_init.setdefault(init["id"], []).append(i)
                init_of[init["id"]] = init
            ordered_groups = sorted(
                init_of.values(),
                key=lambda x: (x["id"] == "", initiative_sort_key(x)),
            )
            groups = [
                (self._initiative_header_row(x, len(by_init[x["id"]]), width),
                 sorted(by_init[x["id"]], key=in_group_key))
                for x in ordered_groups
            ]
        else:
            # a board spanning teams has to merge status groups on (type, name):
            # Linear scopes workflow states to a team, so one "In Progress" per
            # team would otherwise mean one header per team
            merged = self._all_teams
            by_state: dict[str, list[dict]] = {}
            state_of: dict[str, dict] = {}
            for i in issues:
                key = state_group_key(i["state"], merged)
                by_state.setdefault(key, []).append(i)
                prev = state_of.get(key)
                if prev is None or (i["state"]["position"] or 0) < (prev["position"] or 0):
                    state_of[key] = i["state"]
            ordered_states = sorted(state_of.values(), key=state_sort_key)
            groups = [
                (self._header_row(st, len(by_state[state_group_key(st, merged)]), width),
                 sorted(by_state[state_group_key(st, merged)], key=mine_first))
                for st in ordered_states
            ]

        id_w = max((len(i["identifier"]) for i in issues), default=6)
        # a column every row leaves blank is not worth its width
        show_due = width >= DUE_COL_MIN_WIDTH and any(
            i.get("dueDate") for i in issues
        )
        ol.clear_options()
        self._opt_index = {}
        self._header_indices = []
        opts: list[Option] = []
        first = True
        for header, group in groups:
            if not first:
                opts.append(Option(Text(" "), disabled=True))
            first = False
            self._header_indices.append(len(opts))
            opts.append(Option(header, disabled=True))
            for i in group:
                self._opt_index[i["id"]] = len(opts)
                opts.append(
                    Option(self._issue_row(i, width, id_w, show_due), id=i["id"])
                )
        if not opts:
            msg = "no matches" if flt else "no issues"
            opts.append(Option(Text(f"  {msg}", style=C_DIM), disabled=True))
        ol.add_options(opts)

        # a group's first issue sits right after its header row
        self._group_starts = [h + 1 for h in self._header_indices]
        mine_tag = " \uf007 mine \u00b7" if self._mine else ""
        proj_tag = ""
        if self._project_filter is not None:
            pname = next(
                ((i.get("project") or {}).get("name") for i in self._issues
                 if (i.get("project") or {}).get("id", "") == self._project_filter),
                "no project",
            ) or "no project"
            proj_tag = f" \uf07b {pname} \u00b7"
        # with three groupings the active one is worth stating; status is the
        # default the headers already make obvious
        group_tag = (
            f" \uf0ca {self._group_by} \u00b7" if self._group_by != "status" else ""
        )
        sort_tag = " \uf160 priority \u00b7" if self._sort_by == "priority" else ""
        # say when tickets are being held back, and when the hiding is paused
        hide_tag = ""
        if self._hidden_states:
            hide_tag = (
                f" \uf070 {hidden_count} hidden \u00b7" if self._hide_on
                else " \uf06e showing hidden \u00b7"
            )
        self.query_one("#centre").border_subtitle = (
            f"{mine_tag}{proj_tag}{group_tag}{sort_tag}{hide_tag} {len(issues)} issues "
        )
        if keep and keep in self._opt_index:
            ol.highlighted = self._opt_index[keep]
        elif self._opt_index:
            ol.highlighted = min(self._opt_index.values())

    def _header_row(self, state: dict, count: int, width: int) -> Text:
        color = state["color"] or C_SUB
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(f"{state_icon(state)} ", style=color)
        t.append(state["name"], style=f"bold {color}")
        t.append(f" · {count} ", style=C_DIM)
        fill = width - t.cell_len - 1
        if fill > 0:
            t.append("─" * fill, style=C_FAINT)
        return t

    def _project_header_row(self, project: dict, count: int, width: int) -> Text:
        color = project.get("color") or C_DIM
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append("\uf07b ", style=color)
        t.append(project["name"], style=f"bold {color}")
        t.append(f" \u00b7 {count} ", style=C_DIM)
        fill = width - t.cell_len - 1
        if fill > 0:
            t.append("\u2500" * fill, style=C_FAINT)
        return t

    def _initiative_header_row(self, init: dict, count: int, width: int) -> Text:
        color = init.get("color") or C_LAV
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append("\uf024 ", style=color)
        t.append(init["name"], style=f"bold {color}")
        t.append(f" · {count} ", style=C_DIM)
        fill = width - t.cell_len - 1
        if fill > 0:
            t.append("─" * fill, style=C_FAINT)
        return t

    def _identifier_style(self, issue: dict) -> str:
        """What colour an issue's identifier prefix renders in.

        On a board spanning teams the prefix is the only thing saying which
        team a row belongs to, and an initiative bucket can easily mix six of
        them. `_stamp_team` already carries the team's own colour onto every
        issue, so tinting the prefix with it separates those buckets at a
        glance for no extra width and no extra query.

        Single-team boards keep the dim prefix — every row would be the same
        colour, so it would only add noise. Falls back to dim for a team with
        no colour set, and for issues off a cache written before issues
        carried a team.
        """
        if not self._all_teams:
            return C_DIM
        return (self._team_of(issue) or {}).get("color") or C_DIM

    def _issue_row(
        self, issue: dict, width: int, id_w: int, show_due: bool = False
    ) -> Text:
        """One issue line. `show_due` adds a due-date column after `updated`.

        The due date is its own column rather than a replacement for the
        relative update time — both answer different questions, and a row that
        swapped one for the other read as a stale `updated` value. The column
        is only reserved when the board actually has a due date to show, so a
        team that does not use them loses no title width.
        """
        st = issue["state"]
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append(f"{state_icon(st)} ", style=st["color"] or C_SUB)
        t.append(issue["identifier"].ljust(id_w), style=self._identifier_style(issue))
        t.append(" ")

        assignee = (issue.get("assignee") or {}).get("displayName") or ""
        assignee = assignee.split()[0][:10] if assignee else "—"
        due = issue.get("dueDate")
        time_s = rel_time(issue["updatedAt"])
        labels = issue["labels"]["nodes"][:3]
        blocked_by, blocks = block_info(issue)
        badges = []
        if blocked_by:
            badges.append((" \uf056", C_RED))  # blocked by something
        if blocks:
            badges.append((" \uf06a", C_PEACH))  # blocking something

        right_w = 3 + 2 + 10 + 2 + 4  # prio, gap, assignee, gap, updated
        if show_due:
            right_w += 2 + 6  # gap, due date
        title_w = width - 2 - id_w - 1 - right_w - 1
        dots_w = len(labels) * 2 + len(badges) * 2
        title = issue["title"]
        avail = max(title_w - dots_w, 8)
        if len(title) > avail:
            title = title[: avail - 1] + "…"
        t.append(title, style=C_TEXT)
        for badge, color in badges:
            t.append(badge, style=color)
        for lb in labels:
            t.append(" ●", style=lb["color"] or C_DIM)
        pad = title_w - len(title) - dots_w
        if pad > 0:
            t.append(" " * pad)

        t.append(" ")
        t.append_text(priority_cell(issue["priority"]))
        t.append("  ")
        style = C_SUB if assignee != "—" else C_VFAINT
        t.append(assignee.ljust(10), style=style)
        t.append("  ")
        t.append(time_s.rjust(4), style=C_DIM)
        if show_due:
            t.append("  ")
            # blank keeps the column aligned for issues without a due date
            cell = due_date_cell(due) if due else ""
            t.append(cell.rjust(6), style=due_date_style(issue))
        return t

    # ── detail panel ──────────────────────────────────────────────────
    def show_detail(self, issue: dict) -> None:
        self._detail_issue = issue
        parent_w = self.query_one("#d-parent", Static)
        parent_w.update("")
        parent_w.remove_class("visible")
        children_w = self.query_one("#d-children", Vertical)
        children_w.remove_class("visible")
        children_w.remove_children()
        panel = self.query_one("#detail")
        was_closed = not panel.has_class("open")
        panel.add_class("open")
        self.query_one("#split-right").add_class("open")
        if was_closed:
            pop_in(panel, duration=0.18)
        panel.border_title = f"  {issue['identifier']} "
        panel.border_subtitle = f" {rel_time(issue['updatedAt'])} ago "
        self.query_one("#d-title", Static).update(
            Text(issue["title"], style=f"bold {C_TEXT}")
        )
        self._update_detail_meta(issue)
        desc = issue.get("description") or "*no description*"
        self.query_one("#d-desc", Markdown).update(desc)
        self.query_one("#d-scroll", DetailScroll).scroll_home(animate=False)
        self.load_comments(issue)

    def _update_detail_meta(self, issue: dict) -> None:
        st = issue["state"]
        m = Text()
        m.append(f"{state_icon(st)} ", style=st["color"] or C_SUB)
        m.append(st["name"], style=f"bold {st['color'] or C_SUB}")
        m.append("   ")
        m.append_text(priority_cell(issue["priority"]))
        m.append(f" {priority_name(issue['priority'])}", style=C_SUB)
        m.append("   ")
        m.append(" ", style=C_DIM)
        assignee = (issue.get("assignee") or {}).get("displayName") or "unassigned"
        m.append(assignee, style=C_SUB)
        project = issue.get("project")
        if project:
            m.append("   ")
            m.append("\uf07b ", style=project.get("color") or C_DIM)
            m.append(project["name"], style=C_SUB)
        due = issue.get("dueDate")
        if due:
            m.append("   ")
            m.append("\uf133 ", style=due_date_style(issue))
            m.append(f"due {due_date_label(due)}", style=due_date_style(issue))
        labels = issue["labels"]["nodes"]
        if labels:
            m.append("\n")
            for lb in labels:
                m.append(" ", style=lb["color"] or C_DIM)
                m.append(f"{lb['name']}  ", style=C_SUB)
        blocked_by, blocks = block_info(issue)
        if blocked_by or blocks:
            m.append("\n")
            if blocked_by:
                m.append("\uf056 ", style=C_RED)
                m.append("blocked by " + " \u00b7 ".join(blocked_by), style=C_RED)
            if blocked_by and blocks:
                m.append("   ")
            if blocks:
                m.append("\uf06a ", style=C_PEACH)
                m.append("blocks " + " \u00b7 ".join(blocks), style=C_PEACH)
        m.append("\n")
        m.append(" ", style=C_DIM)
        m.append(
            f"created {parse_dt(issue['createdAt']).strftime('%b %d')}"
            f" · updated {rel_time(issue['updatedAt'])} ago",
            style=C_DIM,
        )
        self.query_one("#d-meta", Static).update(m)

    def close_detail(self) -> None:
        self._detail_issue = None
        self.query_one("#detail").remove_class("open")
        self.query_one("#split-right").remove_class("open")
        self.query_one("#issues").focus()

    def _current_issue(self) -> dict | None:
        if self._detail_issue is not None:
            return self._detail_issue
        ol = self.query_one("#issues", NavList)
        if ol.highlighted is None:
            return None
        opt = ol.get_option_at_index(ol.highlighted)
        if opt is None or opt.id is None:
            return None
        return self._issue_by_id.get(opt.id)

    # ── events ────────────────────────────────────────────────────────
    @on(OptionList.OptionSelected, "#teams")
    def _team_selected(self, event: OptionList.OptionSelected) -> None:
        scope = next(
            (t for t in self._sidebar_scopes() if t["id"] == event.option.id), None
        )
        if scope and (self._team is None or scope["id"] != self._team["id"]):
            if self._detail_issue:
                self.close_detail()
            self._load_scope(scope)

    @on(OptionList.OptionSelected, "#issues")
    def _issue_selected(self, event: OptionList.OptionSelected) -> None:
        issue = self._issue_by_id.get(event.option.id or "")
        if issue:
            self.show_detail(issue)
            self.query_one("#d-scroll").focus()

    @on(Input.Changed, "#filter")
    def _filter_changed(self, event: Input.Changed) -> None:
        self._filter = event.value
        self.render_issues()

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self.query_one("#issues").focus()

    # ── actions ───────────────────────────────────────────────────────
    def action_refresh(self) -> None:
        if self._team:
            self._load_scope(self._team)

    def _tick_fx(self) -> None:
        if not CONFIG_OPTIONS.get("animations", True):
            return
        try:
            self.query_one("#profile")
        except Exception:
            return  # DOM not ready or tearing down — timers can outlive it
        # name wave: sweep, rest, repeat — renders only while sweeping
        if self._viewer_name:
            if self._wave_rest > 0:
                self._wave_rest -= 1
            else:
                self._wave_pos += 1
                if self._wave_pos >= len(self._viewer_name):
                    self._wave_pos = -1
                    self._wave_rest = FX_REST_TICKS
                self._update_profile()
                self._update_header()
        # braille spinner while a background refresh is in flight
        if self._refreshing:
            self._spin_frame = (self._spin_frame + 1) % len(SPINNER_FRAMES)
            frame = SPINNER_FRAMES[self._spin_frame]
            try:
                self.query_one("#centre").border_subtitle = (
                    f" {len(self._issues)} \u00b7 {frame} refreshing "
                )
            except Exception:
                pass

    def _update_header(self) -> None:
        if self._org is None or self._viewer_name is None:
            return
        markup = (
            f"[bold {C_BLUE}] \uf03a [/]"
            + wave_markup("ltui", self._wave_pos, f"bold {C_BLUE}", C_LAV)
            + f"[{C_VFAINT}]  \u00b7  [/][{C_SUB}]{escape(self._org)}[/]"
            + f"[{C_VFAINT}] / [/][{C_DIM}]{escape(self._viewer_name)}[/]"
        )
        self.query_one("#appheader", Static).update(markup)

    def _update_profile(self) -> None:
        if self._viewer_name:
            name = wave_markup(
                self._viewer_name, self._wave_pos, f"bold {C_TEXT}", C_BLUE
            )
        else:
            name = f"[bold {C_TEXT}]\u2026[/]"
        org = escape(self._org or "connecting")
        mine = "on" if self._mine else "off"
        mine_color = C_GREEN if self._mine else C_DIM
        self.query_one("#profile", Static).update(
            " " + name + "\n"
            f"[{C_DIM}] {org}[/]\n"
            f"[@click=app.change_theme][{C_SUB}] [/][{C_SUB}]{self.theme}[/][/]\n"
            f"[@click=app.toggle_mine][{C_SUB}] mine [/][{mine_color}]{mine}[/][/]\n"
            f"[@click=app.open_settings][{C_BLUE}] settings[/][/]"
        )

    def action_open_settings(self) -> None:
        if isinstance(self.screen, SettingsModal):
            return

        def done(result: str | None) -> None:
            if result == "pick-hidden":
                self.action_pick_hidden_states()

        self.push_screen(SettingsModal(), done)

    def action_help(self) -> None:
        if isinstance(self.screen, HelpModal):
            return
        self.push_screen(HelpModal())

    def action_change_theme(self) -> None:
        if isinstance(self.screen, ThemeModal):
            return
        self.push_screen(ThemeModal())

    def action_cycle_theme(self) -> None:
        idx = THEME_NAMES.index(self.theme) if self.theme in THEME_NAMES else -1
        self.theme = THEME_NAMES[(idx + 1) % len(THEME_NAMES)]
        self.notify(f" theme → {self.theme}")

    def action_new_ticket(self) -> None:
        team = self._team
        if team is None:
            return
        if self._all_teams:
            # a ticket has to be filed against exactly one team, and the
            # all-teams board deliberately doesn't imply which
            self.notify("pick a team to file a ticket in", severity="warning")
            return

        def done(result: tuple | None) -> None:
            if result:
                self.create_issue(team, result[0], result[1])

        self.push_screen(NewTicketModal(f" new ticket · {team['key']}"), done)

    def action_pick_project(self) -> None:
        projects: dict[str, dict] = {}
        counts: dict[str, int] = {}
        for i in self._issues:
            p = i.get("project") or {"id": "", "name": "no project", "color": None}
            projects[p["id"]] = p
            counts[p["id"]] = counts.get(p["id"], 0) + 1
        opts = []
        row = Text()
        row.append("\uf03a ", style=C_BLUE)
        row.append("all projects", style=C_TEXT)
        if self._project_filter is None:
            row.append("  \uf00c", style=C_GREEN)
        opts.append(Option(row, id="all:"))
        for pid, p in sorted(projects.items(), key=lambda x: (x[0] == "", -counts[x[0]])):
            row = Text()
            row.append("\uf07b ", style=p.get("color") or C_DIM)
            row.append(p["name"], style=C_TEXT)
            row.append(f"  {counts[pid]}", style=C_DIM)
            if self._project_filter == pid:
                row.append("  \uf00c", style=C_GREEN)
            opts.append(Option(row, id=f"proj:{pid}"))

        def done(choice: str | None) -> None:
            if choice is None:
                return
            if choice == "all:":
                self._project_filter = None
            else:
                self._project_filter = choice.removeprefix("proj:")
            self.render_issues()

        self.push_screen(
            PickerModal(
                "filter by project",
                opts,
                pinned={"all:", "proj:"},  # "proj:" is the no-project row
                match_text={f"proj:{pid}": p["name"] for pid, p in projects.items()},
            ),
            done,
        )

    def action_next_group(self) -> None:
        self._jump_group(forward=True)

    def action_prev_group(self) -> None:
        self._jump_group(forward=False)

    def _jump_group(self, forward: bool) -> None:
        ol = self.query_one("#issues", NavList)
        starts = getattr(self, "_group_starts", [])
        if not starts:
            return
        cur = ol.highlighted if ol.highlighted is not None else -1
        if forward:
            target = next((s for s in starts if s > cur), starts[0])
        else:
            prev = [s for s in starts if s < cur]
            target = prev[-1] if prev else starts[-1]
        ol.highlighted = target
        ol.focus()

    def action_focus_left(self) -> None:
        """← walks panes: detail → issues → teams. No-op inside modals."""
        fid = self.focused.id if self.focused else None
        if fid == "d-scroll":
            self.query_one("#issues", NavList).focus()
        elif fid == "issues" and not self._sidebar_hidden:
            self.query_one("#teams", NavList).focus()

    def action_focus_right(self) -> None:
        """→ walks panes: teams → issues → detail, opening it if needed."""
        fid = self.focused.id if self.focused else None
        if fid == "teams":
            self.query_one("#issues", NavList).focus()
        elif fid == "issues":
            issue = self._current_issue()
            if issue is None:
                return
            if self._detail_issue is None:
                self.show_detail(issue)
            self.query_one("#d-scroll").focus()

    def action_command_palette(self) -> None:
        if self.use_command_palette and not CommandPalette.is_open(self):
            self.push_screen(LtuiCommandPalette(id="--command-palette"))

    def action_toggle_group(self) -> None:
        nxt = (GROUP_MODES.index(self._group_by) + 1) % len(GROUP_MODES)
        self._group_by = GROUP_MODES[nxt]
        self._save_state()
        if self._group_by == "initiative" and self._initiatives is None:
            # first look at this board \u2014 group now, fill the headers in when
            # the workspace's initiatives land
            self.load_initiatives(rerender=True)
        self.render_issues()
        self.notify(f"\uf0ca grouping by {self._group_by}")

    def action_toggle_sort(self) -> None:
        nxt = (SORT_MODES.index(self._sort_by) + 1) % len(SORT_MODES)
        self._sort_by = SORT_MODES[nxt]
        self._save_state()
        self.render_issues()
        self.notify(f"\uf160 sorting by {self._sort_by}")

    def action_toggle_hidden(self) -> None:
        if not self._hidden_states:
            self.notify("no statuses hidden yet \u2014 press H to pick some")
            return
        self._hide_on = not self._hide_on
        self._save_state()
        self.render_issues()
        self.notify(
            "\uf070 hiding statuses" if self._hide_on else "\uf06e showing hidden statuses"
        )

    def action_pick_hidden_states(self) -> None:
        # one row per status name on this board, in board order; names hidden
        # elsewhere but absent here are kept through the edit untouched
        seen: dict[str, dict] = {}
        for st in sorted(self._states or [], key=state_sort_key):
            key = (st.get("name") or "").lower()
            if key and key not in seen:
                seen[key] = {"id": key, "name": st["name"], "color": st.get("color")}
        if not seen:
            self.notify("no statuses loaded yet", severity="warning")
            return
        elsewhere = self._hidden_states - seen.keys()

        def done(sel: list[str] | None) -> None:
            if sel is None:
                return
            self._hidden_states = set(sel) | elsewhere
            # choosing what to hide means wanting it hidden
            self._hide_on = True
            self._save_state()
            self.render_issues()
            n = len(self._hidden_states)
            self.notify(f"\uf070 hiding {n} status{'es' if n != 1 else ''}")

        self.push_screen(
            LabelsModal(
                "hide statuses",
                list(seen.values()),
                self._hidden_states & seen.keys(),
            ),
            done,
        )

    def action_toggle_sidebar(self) -> None:
        self._sidebar_hidden = not self._sidebar_hidden
        self.query_one("#main").set_class(self._sidebar_hidden, "no-sidebar")
        if self._sidebar_hidden and self.focused is not None and self.focused.id == "teams":
            self.query_one("#issues", NavList).focus()
        self._save_state()

    def action_toggle_mine(self) -> None:
        self._mine = not self._mine
        self._save_state()
        self._update_profile()
        self.render_issues()

    def action_clear_filters(self) -> None:
        """Turn off every filter at once (project, mine only, hidden
        statuses, the / text) so the whole board is back, and say which
        ones were on."""
        cleared = []
        if self._project_filter is not None:
            self._project_filter = None
            cleared.append("project")
        if self._mine:
            self._mine = False
            self._save_state()
            self._update_profile()
            cleared.append("mine only")
        if self._hide_on and self._hidden_states:
            # show them, but keep the chosen set: h hides them again
            self._hide_on = False
            self._save_state()
            cleared.append("hidden statuses")
        f = self.query_one("#filter", FilterInput)
        if self._filter or f.value:
            cleared.append(f"text \u201c{self._filter or f.value}\u201d")
        if f.has_class("visible"):
            f.action_dismiss_filter()  # empties it; Changed resets _filter
        self._filter = ""
        if not cleared:
            self.notify("no filters on")
            return
        self.render_issues()
        self.notify(f"\uf0b0 cleared: {', '.join(cleared)}", markup=False)

    def action_filter(self) -> None:
        f = self.query_one("#filter", FilterInput)
        f.add_class("visible")
        f.focus()

    def action_back(self) -> None:
        f = self.query_one("#filter", FilterInput)
        if self._detail_issue is not None:
            self.close_detail()
        elif f.has_class("visible"):
            f.action_dismiss_filter()

    def action_change_status(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        # never the merged list the all-teams board renders from: a state id
        # only means anything to the team that owns it
        states = self._states_for(issue)
        if not states:
            return
        opts = []
        for s in sorted(states, key=state_sort_key):
            row = Text()
            row.append(f"{state_icon(s)} ", style=s["color"] or C_SUB)
            row.append(s["name"], style=C_TEXT)
            if s["id"] == issue["state"]["id"]:
                row.append("  ", style=C_GREEN)
            opts.append(Option(row, id=s["id"]))

        def done(state_id: str | None) -> None:
            if state_id and state_id != issue["state"]["id"]:
                self.apply_status(issue, state_id)

        self.push_screen(PickerModal(f"move {issue['identifier']}", opts), done)

    def action_edit_labels(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        self.open_labels(issue)

    @work(exclusive=True, group="members")
    async def open_labels(self, issue: dict) -> None:
        team, scope = self._team_of(issue), self._scope_id()
        if team is None:
            self.notify("no team on this ticket", severity="warning")
            return
        labels = self._team_labels.get(team["id"])
        if labels is None:
            try:
                data = await self.gql(QL_TEAM_LABELS, {"teamId": team["id"]})
                labels = data["team"]["labels"]["nodes"]
            except Exception as e:
                self.notify(f"linear: {e}", severity="error")
                return
            self._team_labels[team["id"]] = labels
        if self._scope_id() != scope:
            return
        if not labels:
            self.notify("this team has no labels yet", severity="warning")
            return
        current = {
            lb["id"] for lb in issue["labels"]["nodes"] if lb.get("id")
        }

        def done(ids: list | None) -> None:
            if ids is not None and set(ids) != current:
                self.apply_labels(issue, ids)

        self.push_screen(
            LabelsModal(f"\uf02b labels \u00b7 {issue['identifier']}", labels, current),
            done,
        )

    @work(group="mutate")
    async def apply_labels(self, issue: dict, label_ids: list) -> None:
        try:
            data = await self.gql(
                M_LABELS, {"id": issue["id"], "labelIds": label_ids}
            )
            issue["labels"] = data["issueUpdate"]["issue"]["labels"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        self.notify(f"\uf02b {issue['identifier']} \u00b7 labels updated")

    def action_move_project(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        self.open_project_picker(issue)

    @work(exclusive=True, group="members")
    async def open_project_picker(self, issue: dict) -> None:
        team, scope = self._team_of(issue), self._scope_id()
        if team is None:
            self.notify("no team on this ticket", severity="warning")
            return
        projects = self._team_projects.get(team["id"])
        if projects is None:
            try:
                data = await self.gql(QL_TEAM_PROJECTS, {"teamId": team["id"]})
                projects = data["team"]["projects"]["nodes"]
            except Exception as e:
                self.notify(f"linear: {e}", severity="error")
                return
            self._team_projects[team["id"]] = projects
        if self._scope_id() != scope:
            return
        current = (issue.get("project") or {}).get("id")
        opts = []
        row = Text()
        row.append("\uf067 ", style=C_GREEN)
        row.append("new project\u2026", style=C_TEXT)
        opts.append(Option(row, id="new:"))
        row = Text()
        row.append("\u25cb ", style=C_DIM)
        row.append("no project", style=C_SUB)
        if current is None:
            row.append("  \uf00c", style=C_GREEN)
        opts.append(Option(row, id="none:"))
        for p in projects:
            row = Text()
            row.append("\uf07b ", style=p.get("color") or C_DIM)
            row.append(p["name"], style=C_TEXT)
            if p["id"] == current:
                row.append("  \uf00c", style=C_GREEN)
            opts.append(Option(row, id=f"proj:{p['id']}"))

        def done(choice: str | None) -> None:
            if choice is None:
                return
            if choice == "new:":
                def named(name: str | None) -> None:
                    if name:
                        self.create_project_and_assign(issue, name)
                self.push_screen(ProjectNameModal(), named)
            elif choice == "none:":
                if current is not None:
                    self.apply_project(issue, None)
            else:
                pid = choice.removeprefix("proj:")
                if pid != current:
                    self.apply_project(issue, pid)

        self.push_screen(
            PickerModal(
                f"move {issue['identifier']} to\u2026",
                opts,
                pinned={"new:", "none:"},
            ),
            done,
        )

    @work(group="mutate")
    async def create_project_and_assign(self, issue: dict, name: str) -> None:
        team = self._team_of(issue)
        if team is None:
            self.notify("no team on this ticket", severity="warning")
            return
        try:
            data = await self.gql(
                M_PROJECT_CREATE, {"name": name, "teamIds": [team["id"]]}
            )
            project = data["projectCreate"]["project"]
        except Exception as e:
            self.notify(f"create project failed: {e}", severity="error")
            return
        self._team_projects.setdefault(team["id"], []).append(project)
        self.notify(f"\uf07b created project {project['name']}")
        self.apply_project(issue, project["id"])

    @work(group="mutate")
    async def apply_project(self, issue: dict, project_id: str | None) -> None:
        try:
            data = await self.gql(
                M_PROJECT, {"id": issue["id"], "projectId": project_id}
            )
            issue["project"] = data["issueUpdate"]["issue"]["project"]
        except Exception as e:
            self.notify(f"update failed: {e}", severity="error")
            return
        self._write_team_cache()
        self.render_issues(keep=issue["id"])
        if self._detail_issue and self._detail_issue["id"] == issue["id"]:
            self._update_detail_meta(issue)
        pname = (issue.get("project") or {}).get("name") or "no project"
        self.notify(f"\uf07b {issue['identifier']} \u2192 {pname}")

    def action_change_priority(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        opts = []
        for p, label in PRIORITIES:
            row = Text()
            row.append_text(priority_cell(p))
            row.append(f" {label}", style=C_TEXT)
            if p == issue["priority"]:
                row.append("  ", style=C_GREEN)
            opts.append(Option(row, id=str(p)))

        def done(pid: str | None) -> None:
            if pid is not None and int(pid) != issue["priority"]:
                self.apply_priority(issue, int(pid))

        self.push_screen(PickerModal(f"priority · {issue['identifier']}", opts), done)

    def action_change_due_date(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        current = issue.get("dueDate")

        def done(due_date: str | None) -> None:
            # None means the modal was canceled; an empty string means clear.
            if due_date is None:
                return
            new_date = due_date or None
            if new_date != current:
                self.apply_due_date(issue, new_date)

        self.push_screen(DueDateModal(issue["identifier"], current), done)

    def action_change_assignee(self) -> None:
        issue = self._current_issue()
        if not issue or self._team is None:
            return
        self.pick_assignee(issue)

    @work(exclusive=True, group="members")
    async def pick_assignee(self, issue: dict) -> None:
        team, scope = self._team_of(issue), self._scope_id()
        if team is None:
            self.notify("no team on this ticket", severity="warning")
            return
        members = self._members.get(team["id"])
        if members is None:
            try:
                data = await self.gql(QL_MEMBERS, {"teamId": team["id"]})
                members = data["team"]["members"]["nodes"]
            except Exception as e:
                self.notify(f"linear: {e}", severity="error")
                return
            self._members[team["id"]] = members
        if self._scope_id() != scope:
            return  # user switched boards while fetching
        current = (issue.get("assignee") or {}).get("id")
        opts = []
        if self._viewer_id:
            row = Text(no_wrap=True, overflow="ellipsis")
            row.append("\uf007 ", style=C_BLUE)
            row.append(f"me ({self._viewer_name})", style=C_TEXT)
            if self._viewer_id == current:
                row.append("  \uf00c", style=C_GREEN)
            opts.append(Option(row, id=self._viewer_id))
        for m in members:
            if m["id"] == self._viewer_id:
                continue
            row = Text(no_wrap=True, overflow="ellipsis")
            row.append("\uf007 ", style=C_MAUVE)
            row.append(m["displayName"], style=C_TEXT)
            if m["id"] == current:
                row.append("  \uf00c", style=C_GREEN)
            opts.append(Option(row, id=m["id"]))
        row = Text()
        row.append("\uf05e ", style=C_DIM)
        row.append("unassign", style=C_SUB)
        if current is None:
            row.append("  \uf00c", style=C_GREEN)
        opts.append(Option(row, id="none:"))

        def done(assignee_id: str | None) -> None:
            if assignee_id is None:
                return
            new_id = None if assignee_id == "none:" else assignee_id
            if new_id != current:
                self.apply_assignee(issue, new_id)

        self.push_screen(PickerModal(f"assign {issue['identifier']}", opts), done)

    def action_add_comment(self) -> None:
        issue = self._current_issue()
        if not issue:
            return

        def done(body: str | None) -> None:
            if body:
                self.submit_comment(issue, body)

        self.push_screen(CommentModal(f" comment on {issue['identifier']}"), done)

    def action_edit_description(self) -> None:
        """Edit the description in $VISUAL / $EDITOR (the app suspends while
        it runs), or in an in-app box when neither is set or the terminal
        can't hand over control."""
        issue = self._current_issue()
        if not issue:
            return
        current = (issue.get("description") or "").strip()

        def done(text: str | None) -> None:
            # None is a cancel; "" clears the description.
            if text is None:
                return
            text = text.strip()
            if text == current:
                self.notify(f" {issue['identifier']} description unchanged")
                return
            self.apply_description(issue, text)

        editor = preferred_editor()
        if editor:
            try:
                with self.suspend():
                    text = edit_in_editor(editor, current + "\n" if current else "")
            except SuspendNotSupported:
                pass  # e.g. textual-web: use the in-app box instead
            except OSError as e:
                self.notify(f"couldn't start {editor[0]}: {e}", severity="error")
                return
            else:
                if text is None:
                    self.notify(f"{editor[0]} exited with an error; nothing saved",
                                severity="warning")
                done(text)
                return
        self.push_screen(
            CommentModal(
                f" description · {issue['identifier']}",
                text=current,
                button=" save",
                verb="save",
            ),
            done,
        )

    def action_open_browser(self) -> None:
        issue = self._current_issue()
        if issue and issue.get("url"):
            webbrowser.open(issue["url"])
            self.notify(f" opened {issue['identifier']}")

    def action_run_script(self) -> None:
        """Run the local custom script from ~/.linear/coding-tools.json against
        the selected issue — the same hook Linear desktop's "Work on issue →
        Custom script" fires, with the same LINEAR_* env contract, so one
        script serves both."""
        issue = self._current_issue()
        if not issue:
            return
        try:
            cfg = json.loads(LINEAR_CODING_TOOLS.read_text()).get("openIssue") or {}
        except FileNotFoundError:
            self.notify(f" no {LINEAR_CODING_TOOLS}", severity="error")
            return
        except Exception as e:
            self.notify(f" bad coding-tools.json: {e}", severity="error")
            return
        if not cfg.get("path"):
            self.notify(" coding-tools.json: openIssue.path missing", severity="error")
            return
        self._launch_script(cfg, issue, "script")

    def action_run_custom_script(self, index: int) -> None:
        """Run scripts[index] from config.json — bound to its "key" and listed
        in the command palette under its "name"."""
        if not 0 <= index < len(SCRIPTS):
            return
        issue = self._current_issue()
        if not issue:
            self.notify(" no ticket highlighted", severity="warning")
            return
        script = SCRIPTS[index]
        self._launch_script(
            script, issue, script["name"], script["message"], script["done_message"]
        )

    def get_system_commands(self, screen):
        yield from super().get_system_commands(screen)
        yield SystemCommand(
            "Toggle teams sidebar",
            "show or hide the teams and profile panes",
            self.action_toggle_sidebar,
        )
        if LINEAR_CODING_TOOLS.exists():
            yield SystemCommand(
                "Run custom script",
                f"the {LINEAR_CODING_TOOLS.name} script, on the highlighted ticket",
                self.action_run_script,
            )
        for index, script in enumerate(SCRIPTS):
            yield SystemCommand(
                script["name"],
                script["description"] or f"run {script['path']} on the highlighted ticket",
                partial(self.action_run_custom_script, index),
            )

    def _launch_script(
        self, cfg: dict, issue: dict, label: str, message: str = "",
        done_message: str = "",
    ) -> None:
        """Launch a coding-tools-style {path, args, env} script, detached,
        against `issue` with the LINEAR_* env contract.

        Toasts `message` (placeholders filled in) on launch, or a generic
        "launched" line without one. When the script exits 0, `done_message`
        (if any) is toasted with {{stdout}} filled in from its output; if it
        exits non-zero, an error toast shows the tail of its stderr."""
        path = Path(str(cfg["path"])).expanduser()

        title = issue.get("title") or ""
        body = issue.get("description") or ""
        tmpl = {
            "issue.identifier": issue.get("identifier") or "",
            "issue.branchName": (
                issue.get("branchName") or (issue.get("identifier") or "").lower()
            ),
            "issue.title": title,
            "issue.url": issue.get("url") or "",
            "project.name": (issue.get("project") or {}).get("name") or "",
            "context": f"{title}\n\n{body}".strip(),
            "workDir": str(Path.cwd()),
        }

        def interp(s: str) -> str:
            # one pass: a {{...}} that arrives *inside* ticket text — which
            # anyone with workspace access can write — stays literal instead
            # of being expanded on a later iteration.
            return PLACEHOLDER.sub(lambda m: tmpl.get(m[1], m[0]), s)

        # Linear renders its "Prompt template" setting before handing the
        # script LINEAR_PROMPT; do the same so both entry points agree.
        try:
            template = LINEAR_PROMPT_TEMPLATE.read_text()
        except Exception:
            template = "{{context}}"
        tmpl["prompt"] = interp(template).strip()

        exported = {
            "LINEAR_ISSUE_IDENTIFIER": tmpl["issue.identifier"],
            "LINEAR_ISSUE_BRANCH_NAME": tmpl["issue.branchName"],
            "LINEAR_ISSUE_TITLE": tmpl["issue.title"],
            "LINEAR_ISSUE_URL": tmpl["issue.url"],
            "LINEAR_PROJECT_NAME": tmpl["project.name"],
            "LINEAR_PROMPT": tmpl["prompt"],
            "LINEAR_WORK_DIR": tmpl["workDir"],
        }
        # Linear's semantics: an "env" list selects which vars to expose. ltui
        # owns the whole LINEAR_ namespace in the child, so what the allowlist
        # leaves out is genuinely absent rather than inherited from our own
        # environment behind the user's back — LINEAR_API_KEY above all. A
        # name that isn't ours but is in our environment can still be listed
        # explicitly, which makes passing the key along a deliberate act.
        wanted = cfg.get("env")
        if isinstance(wanted, list) and wanted:
            exported = {
                k: exported.get(k, os.environ.get(k, ""))
                for k in wanted
                if isinstance(k, str) and (k in exported or k in os.environ)
            }
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("LINEAR_")}

        argv = [str(path), *(interp(str(a)) for a in (cfg.get("args") or []))]
        # stderr goes to an anonymous temp file rather than a pipe: a script
        # that leaves something running (a tmux server, a `cmd &`) hands it
        # the descriptor, and a pipe would then never reach EOF
        err = tempfile.TemporaryFile()
        # stdout is only worth keeping when a done_message wants it
        out = tempfile.TemporaryFile() if done_message else None
        try:
            proc = subprocess.Popen(
                argv,
                env={**inherited, **exported, "LINEAR_TOOL_COMMAND": "ltui"},
                stdin=subprocess.DEVNULL,
                stdout=out if out is not None else subprocess.DEVNULL,
                stderr=err,
                start_new_session=True,  # never fight the TUI for the tty
            )
        except Exception as e:
            err.close()
            if out is not None:
                out.close()
            self.notify(f" {escape(label)} failed: {e}", severity="error")
            return
        if message:
            self.notify(interp(message), markup=False)
        else:
            self.notify(f" {escape(label)} launched for {issue['identifier']}")

        def render_done(stdout: str) -> str:
            # one pass over the template, as with args: placeholder-looking
            # text in the ticket or the output stays literal
            values = {**tmpl, "stdout": stdout}
            return PLACEHOLDER.sub(lambda m: values.get(m[1], m[0]), done_message).strip()

        self._watch_script(proc, err, out, label, render_done if done_message else None)

    def _watch_script(self, proc: subprocess.Popen, err, out, label: str, render_done) -> None:
        """Wait for a launched script on a daemon thread — so a long-running
        one never holds up quitting — then toast its done_message (with its
        stdout) on success, or its stderr on failure."""

        def read(f) -> str:
            f.seek(0)
            return script_output_text(f.read())

        def wait() -> None:
            code = proc.wait()
            try:
                if code != 0:
                    report = partial(self._script_failed, label, code, read(err))
                elif render_done is not None:
                    text = render_done(read(out)) or f"{label} finished"
                    report = partial(self.notify, text, markup=False)
                else:
                    return
            finally:
                err.close()
                if out is not None:
                    out.close()
            try:
                self.call_from_thread(report)
            except Exception:
                pass  # ltui quit while the script was still running

        threading.Thread(target=wait, name=f"script:{label}", daemon=True).start()

    def _script_failed(self, label: str, code: int, detail: str) -> None:
        self.notify(
            detail or f"exited with code {code}",
            title=f"{label} failed",
            severity="error",
            timeout=12,
            markup=False,
        )

    def action_yank(self) -> None:
        issue = self._current_issue()
        if not issue:
            return
        # old disk caches predate branchName — fall back to a sane guess
        branch = issue.get("branchName") or issue["identifier"].lower()
        opts = []
        for icon, label, value in (
            ("\ue725", "branch", branch),
            ("\uf0c1", "url", issue.get("url") or ""),
            ("\uf02b", "identifier", issue["identifier"]),
        ):
            if not value:
                continue
            row = Text(no_wrap=True, overflow="ellipsis")
            row.append(f"{icon} ", style=C_MAUVE)
            row.append(label, style=C_TEXT)
            row.append(f"  {value}", style=C_DIM)
            opts.append(Option(row, id=value))

        def done(value: str | None) -> None:
            if not value:
                return
            self.copy_to_clipboard(value)
            disp = value if len(value) <= 50 else value[:49] + "…"
            self.notify(f" copied {escape(disp)}")

        self.push_screen(PickerModal(f"yank · {issue['identifier']}", opts), done)


HELP = """ltui - a fast, clean TUI for Linear   https://github.com/Gheat1/ltui

usage: ltui [--version] [--help] [--init-config]

config: ~/.config/ltui/config.json remaps any keybind and sets options
        (auto_refresh_seconds, animations). ltui --init-config writes a
        starter file. changes apply on restart.

auth: LINEAR_API_KEY env var, ~/.config/ltui/config.toml, or
      linear-cli's config. no key? ltui asks on first launch.

keys: enter open ticket   n new   s status   p priority   d due date
      c comment   e edit description ($VISUAL / $EDITOR)
      a assign   l labels   P project   o browser   y yank   / filter
      x run ~/.linear/coding-tools.json custom script on the ticket
        (more scripts, each with its own key: "scripts" in config.json)
      m mine only   C clear all filters   v group status/project/initiative
      V one project   S sort recent/priority   t theme
      h show/hide hidden statuses   H choose statuses to hide
      , settings   j/k navigate   g/G top/bottom   r refresh   ? help
      q quit

arrows: up/down move · left/right walk the panes teams - issues - detail
        (right on a ticket opens it; every list takes arrows everywhere)

vim:  j/k move   g/G ends   ctrl+d/u half page   ctrl+f/b page
      [ / ] previous / next group   : or ctrl+p command palette
      (inside it: ctrl+n / ctrl+p next / previous)

pickers: / filters the list (project, assignee, status...) as you type;
         ctrl+n / ctrl+p or arrows move, enter picks, esc clears

mouse: everything clicks; drag the panel dividers to resize,
       double-click a divider to reset"""


def main() -> None:
    if "--version" in sys.argv or "-v" in sys.argv:
        print(f"ltui {__version__}")
        return
    if "--help" in sys.argv or "-h" in sys.argv:
        print(f"ltui {__version__}\n{HELP}")
        return
    if "--init-config" in sys.argv:
        if LTUI_JSON_CONFIG.exists():
            print(f"config already exists: {LTUI_JSON_CONFIG}")
            return
        LTUI_JSON_CONFIG.parent.mkdir(parents=True, exist_ok=True)
        LTUI_JSON_CONFIG.write_text(CONFIG_TEMPLATE)
        print(f"wrote {LTUI_JSON_CONFIG} — remap keys, tweak options, restart ltui")
        return
    LTUI().run()


if __name__ == "__main__":
    main()
