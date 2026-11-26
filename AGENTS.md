# Session Index — Agent Guide

Session Index records Claude Code, Pi, and Codex conversations as searchable sessions with Clean Transcripts, summaries, headlines, and extracted facts, then injects relevant recent sessions into new conversations. It is a single-user tool: the person running you owns the indexed data. Agents reach it through the `session-search` skill, the `cli.py` commands, and the `sessions` terminal browser. Domain terms are defined in `CONTEXT.md`; non-obvious decisions are recorded in `docs/adr/`.

## Working in this repo
- Run scripts with `uv run` (not `python3`). Python 3.11+; runtime dependencies stay minimal (`rapidfuzz` is the one allowed addition, see `docs/adr/0001-rapidfuzz-for-evidence-find.md`).
- `~/.session-index/` is the user's live data: `sessions.db` (SQLite, WAL mode), `transcripts/{session_id}.md`, `logs/session-index.log` (monthly rotation), and `refresh-jobs/{source}/{session-id}/`. Source JSONL lives in `~/.claude/projects/{encoded_path}/`, `~/.pi/agent/sessions/--<cwd>--/`, and `$CODEX_HOME/sessions/YYYY/MM/DD/`. Read any of it freely. Writing to it (backfills, `prune`, `manage` deletions, migrations, re-indexing) needs the user's go-ahead and a backup first: `sqlite3 ~/.session-index/sessions.db ".backup ~/.session-index/backups/sessions-<date>-<purpose>.db"`.
- Summaries, headlines, Substance Bands, and Pi/GPT benchmarks run through Pi's `openai` provider on the user's subscription, and the legacy benchmark uses local Ollama; neither is billed per call, so run them as the task needs. Anything billed per call, such as an API key or a paid tier, needs an estimated cost and the user's decision first.
- The tests use temporary directories and fixture databases, never the live data. Run them without asking: `uv run --with pytest -m pytest tests/` (about 20 seconds; terminal-rendering tests skip without `tmux`). Before reporting done, run the tests covering what you changed, and the full suite when hooks, the database, or indexing changed.

## Invariants
- **Hooks never block:** every hook exits 0, wraps its work in try/except, and sets its own timeout. Indexing and summaries run in detached per-session workers queued by Claude Stop/SessionEnd, Pi turn/shutdown, and Codex Stop/Interrupt/SubagentStop/SessionEnd, so no hook or extension event waits on them.
- **Message threshold:** a session is indexed once it has at least one user and one assistant message.
- **Summary refresh cadence:** the first qualifying snapshot summarizes immediately; later refreshes wait for 180 idle seconds or 10,000 new rendered conversation characters, with a 60-second cooldown on the content trigger.
- **Models:** summaries and Substance Bands share one headless Pi call (`openai/gpt-6-luna`, medium thinking); headlines come from a separate call over the full transcript. `client.py` is the legacy Ollama fallback, and `gemma4:e2b` is the only local model it may use because Ollama serves one model at a time (see `SUMMARIZATION.md`).

## Log format
```
HH:MM:SS.mmm [sid_6] hook_name          | message
```

## Where to look
- `CONTEXT.md` before naming a new concept; `docs/adr/` before reopening a settled decision.
- `docs/debugging.md` when a hook, refresh, or context injection misbehaves.
- `docs/session-index-cli-onboarding.md` when answering a question about past sessions with `find`, `inspect`, or `query`.
- `SUMMARIZATION.md` for the production summarization configuration and its constraints; `docs/benchmarking.md` to evaluate a prompt or model change.
- `clean_pi_transcript.py` turns a raw Pi JSONL into readable Markdown (`uv run clean_pi_transcript.py <file>`). It is deliberately not exposed through the CLI or any skill.

## Pi adapter ownership
The `.pi` repository owns all Pi TypeScript adapter code in `agent/extensions/session-index/` and its tests: lifecycle wiring, environment helpers, workflow refresh, and displays. Session Index owns the Python backend, including Pi parsing, `hooks/pi_index.py`, `hooks/pi_context.py`, and the core indexing/storage pipeline. The adapter invokes those Python entry points and `cli.py current --json` from the Session Index checkout using the public `SESSION_INDEX_*` identity contract; keep this process boundary rather than adding a parallel shim. `node install.js --target pi` manages only the `session-search` skill, and install/uninstall must leave independently owned Pi extensions untouched, including with legacy manifests.

## Skill maintenance
`skills/session-search/` is the agent-facing interface. When a CLI command or option changes, update `skills/session-search/SKILL.md` and the thin wrapper in `skills/session-search/scripts/`. `SKILL.md` covers only what an agent runs to answer questions; the `manage` browser is for people and is documented in the README alone, since describing it in the skill adds context an agent never acts on. Wrappers resolve the repo root, import the `cli.py` command function, parse only their own arguments, and delegate; CLI logic lives in `cli.py` only. Installed Claude/Codex/Pi skill paths are symlinks into this repo, so changes take effect without reinstalling.

## Session manager TUI (`manage_tui.py`)
The `sessions` alias opens `cli.py manage`, a dependency-free curses browser. The user plans to grow it with richer previews and more per-session actions, so new work should extend the structure below rather than add a parallel mechanism.

**Layout.** The header is the view controls: `/` search, `f` filters, `s` sort, each key followed by its current value, plus `c reset` only when something is set. The body is the session list and the preview, side by side at 112+ columns and stacked below that. The footer is a status line and an action bar. Panels (search, filters, sort, help, the Side Chat and Subagent Run pickers), the delete confirmation, and the transcript reader replace the whole screen so nothing competes with them.

**Project scope.** The Project picker selects All projects, a `Group: <name>` from `~/.pi/agent/project-context.json`, or one project, never a group and project together. Group loading and canonical-path matching live in `project_groups.py`, shared with recent-context injection; checkout locations and display-name prefixes do not determine membership.

**Show each fact once.** Header values are the only place view state appears. The list heading shows the position (`12 of 2,861`), so rows carry no position numbers. Row subtitles show project, date, provider, then indexed message counts (`3 user / 8 asst`, with `?` for an unknown count), all in the existing metadata style. The preview has a fixed identity block (headline, project with any non-default branch, date · provider · ID with the transcript's estimated tokens, state, then the native resume command that `y` copies, with the Substance Band on the heading's right; unassessed shows nothing) and a scrollable body (match excerpts, summary, user-message sample, Side Chats, Subagent Run agent types); in stacked mode it drops what the list row already shows, and `PREVIEWED_MATCH_FIELDS` keeps excerpts from repeating the headline or summary. The status line reports only outcomes the screen cannot show otherwise (hide/unhide, delete, copy, errors, near-match fallback) and clears on the next key.

**User-message preview.** Below the summary, show the first two and last two indexed user messages in chronological order, with a muted omitted-message count between them. Four or fewer messages appear once each without an omission line. Messages use the transcript's shaded user band and left bar, with muted original message numbers and a blank row between messages; the omission count stays unshaded. Each message is limited to three wrapped lines with an ellipsis when truncated; the full text remains in the transcript reader. User messages appear only in this section, not also as the summary fallback.

**Reading transcripts.** Enter opens the selected session's Clean Transcript in one reader (`Reader`, `self.readers`) used for every transcript: an identity block (headline, project · date · provider · estimated tokens, absolute path that `c` copies) over the scrolling conversation, with the transcript's own header and Related artifacts stripped. Side Chats and Subagent Runs are secondary to their session (`CHILD_PANELS`): `s` or `a` opens a picker from the reader, the chosen child opens in the same reader above its session's transcript, and Esc pops one level back toward the list. `manage_transcript.py` turns transcript text into rows of role-named spans without curses: user and prompt turns become a shaded band kept as typed, and assistant turns render Markdown as Pi's `pi-tui` Markdown component does, line by line so each transcript line maps to its rows (search jumps and resize anchoring use that map). Tool-call lines and Subagent Run pointers stay muted rather than parsed.

**Color roles.** Colors come from the user's Pi theme (`~/.pi/agent/themes/claude-code-dark.json`), mapped to the nearest xterm-256 colors in `PALETTE`, so the browser looks like the rest of their harness. Draw code names a role from `self.styles` rather than a curses color, so a palette change is one edit and `NO_COLOR` (bold/dim/reverse only) keeps the same hierarchy. State is also spelled out in text (`hidden`), so color never carries meaning alone.

| Role | Use for | Not for |
|------|---------|---------|
| `strong` | The one primary item in a region: preview headline, panel title | List titles (default weight), metadata |
| default (`0`) | Body text: list titles, summaries, status messages | — |
| `muted` | Metadata, captions, placeholders, default-valued controls, hint actions | Anything the user must act on |
| `dim` | Keys in hints and header controls (Pi's `dim`) | Text the user reads |
| `accent` | State: user-set header values, text inputs, the active picker tab | Content, IDs, decoration, hint keys |
| `border` | Rules, the pane divider, panel frames | Text |
| `selected` | The focused row in the list or a picker: white on the dark selection background; inside it, `selected_accent` for the `›` marker and `selected_muted` for metadata | — |
| `state` | Non-default session state (currently `hidden`) | Errors |
| `danger` | Destructive actions and errors | Warnings about state |
| `heading`, `bullet`, `code`, `link`, `quote` | Markdown in assistant turns, as Pi's `mdHeading` (accent), `mdListBullet` (accent), `mdCode`, `mdLink`, `mdQuote` | Anything outside a transcript |
| `band`, `band_muted` | User messages in the preview and transcript: text and its bar/label on the selection background | Assistant turns |
| `match` | Search matches in a transcript, on an accent background so they differ from accent headings | — |

**Conventions.** Token estimates are the Clean Transcript's bytes ÷ 4 (`estimated_tokens`), written as Pi writes them (`~850 tokens`, `~42k tokens`, `~1.2m tokens`), close a metadata line only when they fit whole, and sit at the right of Side Chat and Subagent Run picker rows. Key hints go through `draw_keys`, which renders Pi's hint format (lowercase `dim` key, `muted` action, ` · ` between hints; an optional style makes a destructive key `danger`) so every hint reads the same, and any key shown in a hint also has a `HELP_LINES` row. Horizontal strokes are ASCII `-` (`rule`, transcript tables and rules), because macOS curses corrupts runs of a repeated Unicode glyph on terminals that advertise REP, such as Ghostty. Clipping ends in an ellipsis (`put`, `ellipsized`) so a truncated project name cannot pass for a whole one. Indexed text is user data, never terminal markup: session fields go through `plain()` and `put` replaces any remaining control characters. The list is one continuous scroll over absolute positions (`index`, `top`); query chunks (`CHUNK_SIZE`) are a fetch detail the user never sees. ↑/↓ move one session, Shift+↑/↓ (and Option/Ctrl, ←/→) jump one screen of rows.

**Adding a session action.** Add it to `session_actions()` (the label can depend on session state), handle its key in `handle_key`, and add a `HELP_LINES` row; the action bar builds itself from `session_actions()`. An action that destroys data gets its own confirmation screen like delete, where only `y` proceeds and other keys do nothing.

**Checking a UI change.** Render it in tmux against a copy of the database (`sqlite3 ~/.session-index/sessions.db ".backup <scratch>/copy.db"`) at 150×40, 100×34, and 60×24, with and without `NO_COLOR`, and look for clipping, overlap, and lost hierarchy. `tests/test_manage_terminal.py` shows the harness.
