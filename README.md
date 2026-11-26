# session-index

Automatic indexing, summarization, and search for Claude Code, Pi, and Codex conversations.

## What it does

- **Claude Code hooks** — refresh active-session artifacts after turns, force a final refresh on SessionEnd, and inject recent context on SessionStart
- **Pi integration** — the `.pi`-owned extension refreshes active-session artifacts after turns/shutdown and injects recent context before the first prompt in a session
- **Codex hooks** — refresh artifacts on Stop, Interrupt, and SubagentStop; finalize on SessionEnd; inject recent context and recover pending work on SessionStart
- **Hybrid summary refresh** — summarize the first qualifying turn immediately, then after 180 idle seconds or 10,000 new conversation characters
- **Unified DB** — stores all supported sources in `~/.session-index/sessions.db`
- **Clean transcripts** — writes compact markdown transcripts to `~/.session-index/transcripts/`
- **Tool logs** — writes separate per-session tool-call logs to `~/.session-index/transcripts/*.tools.md` when full indexing runs
- **Pi Side Chats** — indexes automatically archived conversations as searchable child transcripts with routing headlines, never independent sessions
- **Skill Invocation audits** — normalizes slash commands, Pi skill envelopes, provider Skill tools, and exact `SKILL.md` reads into the canonical `skill_invocations` table
- **CLI** — `find`, `inspect`, `query`, interactive session management, backfill, status, and current-session lookup from the terminal
- **Skills** — `session-search` for indexed history and Codex `$current-session` for the active conversation's cleaned paths

## Prerequisites

- [Node.js](https://nodejs.org) (for the installer)
- Python 3.11+
- [uv](https://github.com/astral-sh/uv) (for running scripts)
- [Pi](https://pi.dev) authenticated with a GPT-capable provider (default summaries use `openai/gpt-6-luna`)
- Optional fallback: [Ollama](https://ollama.ai) with the configured local model

## Quick start

```bash
git clone https://github.com/rolandtolnay/session-index.git
cd session-index
node install.js
pi          # then run /login and choose OpenAI (the openai provider)
```

By default the installer sets up resources for all three runtimes:

- Claude Code: skill symlink in `~/.claude/skills/` and hooks in `~/.claude/settings.json`
- Pi: `session-search` skill symlink in `~/.pi/agent/skills/` only
- Codex: `session-search` and `current-session` skill symlinks in `~/.codex/skills/`, plus lifecycle hooks in `~/.codex/hooks.json`

Install one target only:

```bash
node install.js --target claude
node install.js --target pi
node install.js --target codex
```

Uninstall:

```bash
node install.js --uninstall
node install.js --uninstall --target pi
node install.js --uninstall --target codex
```

After installing the Pi skill, run `/reload` in Pi or restart Pi. The `.pi` harness owns and installs all Pi TypeScript adapter code under `agent/extensions/session-index/`, including lifecycle wiring, environment helpers, workflow refresh, and displays. This installer never creates, updates, or removes the Pi extension, even when uninstalling with an older manifest that lists it. Automatic Pi indexing, recent-context injection, and `/current-session` require that separately managed extension.

Session Index remains the Python backend: Pi parsing, indexing, identity resolution, storage, and generated artifacts stay here. The `.pi` adapter calls `uv run cli.py current --json` for metadata, `uv run hooks/pi_index.py` for indexing/refresh, and `uv run hooks/pi_context.py` for recent context, using this repository as its working directory. The `SESSION_INDEX_*` runtime environment contract is documented under [Current session lookup](#current-session-lookup).

After installing the Codex integration, restart Codex and use `/hooks` to review and trust the Session Index lifecycle hooks. Codex skips new or changed non-managed hooks until they are trusted.
In Codex, invoke `$current-session` to display the canonical Clean Transcript and Tool Log paths for the active conversation.

## Summary model configuration

Summaries with Substance Bands (`substantial`, `useful`, `low_value`) and separately generated Session Headlines (target 8-15 words, hard maximum 15) run in the background through isolated headless Pi print-mode processes. Defaults:

```bash
SESSION_INDEX_SUMMARY_MODEL=openai/gpt-6-luna
SESSION_INDEX_SUMMARY_THINKING=medium
SESSION_INDEX_SUMMARY_TIMEOUT=180
SESSION_INDEX_SUMMARY_IDLE_SECONDS=180
SESSION_INDEX_SUMMARY_CONTENT_CHARS=10000
SESSION_INDEX_SUMMARY_CONTENT_COOLDOWN_SECONDS=60
```

The model/thinking overrides apply to summaries, Substance Bands, Session Headlines, and Side Chat Headlines. Set `SESSION_INDEX_DISABLE_PI_SUMMARIZER=1` to skip Pi and use the legacy summary fallback path; headlines and classification require Pi. Failed assessments preserve the last successful band; unassessed sessions are not classified as low-value.

For every supported provider, the first session snapshot with at least one user and one assistant message gets deterministic artifacts plus an immediate summary/headline attempt. Later assistant turns refresh deterministic artifacts immediately. Summary/headline refreshes are coalesced per session and run after either the idle interval or the configured amount of newly rendered user/assistant content; content-trigger attempts observe the cooldown. Claude/Codex SessionEnd and Pi shutdown force a final refresh. Codex Interrupt also preserves partial turns that meet the message threshold; SubagentStop refreshes parent-owned child evidence. SessionStart restarts stranded Codex jobs. `SESSION_INDEX_CODEX_SUMMARY_IDLE_SECONDS` remains a compatibility fallback when the shared idle variable is unset.

## Pi Side Chat archives

The shared Side Chat extension in the local Pi harness saves completed exchanges and Focused Content as non-context custom entries in the originating parent's raw JSONL. Session Index derives `transcripts/<parent-id>/side-chat-<uuid>.md`; the parent Clean Transcript includes only a routing label and link in **Related artifacts**. Reading the child conversation is explicit, and archival does not import it into the parent model's context or description inputs.

Pi defers writes before the parent's first assistant message. Side Chat warns while archival is pending; those records become recoverable once Pi flushes the parent. An exit before that flush can lose the pending exchanges.

Side Chats receive child-only routing headlines asynchronously after closure, with a first-question fallback. Full/summary indexing recovers missing headlines, including after an interrupted close. Deterministic-only indexing and backfills do not call a model. Side Chats have no independent session rows, summaries, Substance Bands, or recents entries. Search includes their questions and answers, returns their parent once, and supplies child inspection refs.

Saved children block automatic low-value pruning. Explicit parent deletion removes owned generated child artifacts but retains source JSONL. Manual exports and imports remain separate actions; previously discarded Side Chats cannot be recovered. This requires the matching shared Side Chat producer in the local Pi harness, not just the Session Index extension; reload Pi after updating both.

## Pi worktree continuations

New explicit transfers through the local Pi Branch and Close Branch workflows retain one indexed conversation, its original ID, and its generated paths. The selected continuation supplies the main history once; Side Chats and Subagent Runs from contributing sources remain accessible under that owner. Successful transfers and completed closes queue refresh without another exchange or a Linear update. Reload Pi after updating both repositories.

Ordinary forks/clones and historical unmarked transfers are not automatically consolidated. The optional [one-time Pi consolidation](docs/pi-consolidation.md) rehearses high-confidence historical worktree chains and requires approval before applying them. Reopening a transferred ancestor does not create a record; new conversation activity there creates a separate indexed fork, with previously owned children staying with the original conversation. Raw Pi files and native identities remain unchanged.

## Backfill existing conversations

Hooks/extensions index new Claude, Pi, and Codex conversations automatically. Backfill remains the historical import and repair path.

By default, backfill regenerates only deterministic artifacts and facts: Clean Transcripts, Tool Logs, Subagent Run and Side Chat transcripts, and structured fact tables. It does not run the LLM summarizer.

```bash
uv run cli.py backfill --source all
```

Source-specific deterministic backfill:

```bash
uv run cli.py backfill --source claude
uv run cli.py backfill --source pi
uv run cli.py backfill --source codex
```

Progress is per-session and idempotent — safe to interrupt and resume. Canonical IDs use `cc:`, `pi:`, or `codex:` followed by 16 hexadecimal hash characters; the full provider ID is retained separately as `native_session_id`.

Codex defaults:

```text
~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl
~/.codex/archived_sessions/rollout-*.jsonl
```

Codex reads completed conversation and tool items, with a legacy rollout fallback. Child runs belong to their parent; historical standalone child rows remain directly inspectable but are excluded from top-level results. See [Codex compatibility and recovery](docs/debugging.md#codex-compatibility-and-recovery).

Answers to Codex `request_user_input` questions are matched by question ID and saved as user input in the Clean Transcript and as searchable question-answer facts. Empty, cancelled, failed, or malformed results do not imply an answer. Asynchronous question tools return an acknowledgement; subsequent replies remain ordinary user messages and are not guessed into structured answer facts.

`SESSION_INDEX_CODEX_HOME` overrides Codex discovery for Session Index-specific testing. Otherwise discovery follows `CODEX_HOME`, then `~/.codex`.

Override those roots when needed:

```bash
uv run cli.py backfill --source codex \
  --codex-session-dir /path/to/sessions \
  --codex-archived-dir /path/to/archived_sessions
```

To force-regenerate deterministic artifacts and fact tables, including historical Skill Invocations:

```bash
uv run cli.py backfill --source all --force
```

For scoped validation, run the same command with `--session SESSION_ID` before a full backfill.

Summary regeneration is opt-in. Each successful summary is followed by a separate headline-generation call; sessions are considered complete only when both fields exist:

```bash
uv run cli.py backfill --source all --with-summary
```

Claude and Codex SessionStart hooks and Pi's first-prompt extension use the same recent-context builder. Codex returns the context through `hookSpecificOutput.additionalContext` on startup, resume, clear, and compaction; no model call is needed. Recent context keeps the latest seven current-project sessions. Configured project groups target 14 sessions from their related projects' seven most recent active UTC dates, ensuring each project represented on those dates has a representative even if that exceeds 14. The remaining “Other projects” section selects up to 21 sessions using its own seven most recent active dates. Only eligible substantial, useful, or unclassified sessions with existing Clean Transcripts establish active dates; hidden sessions, subagents, missing transcripts, and low-value-only days do not advance a window. Each pool advances independently, without a calendar-age cutoff, so breaks and unrelated work do not erase a group's context. Both sections prefer substantial sessions, then useful sessions, newest first within each band. Unknown assessments compete with useful sessions; low-value sessions appear only when needed for group-project coverage on selected dates.

To populate missing bands for eligible recent sessions without regenerating their summaries or artifacts:

```bash
uv run backfill_substance.py          # preview, no model calls or database updates
uv run backfill_substance.py --apply  # classify existing Clean Transcripts; safe to resume
```

## Project identity and locations

A local Git repository and its linked worktrees are one project. Independent clones and same-name folders remain separate; non-Git folders are identified by normalized absolute path. No name-prefix or remote-URL rule merges projects. Project-group selectors match canonical project paths, so a worktree's physical location does not change group membership.

External context loaders can call `python3 project_identity.py --cwd /path/to/worktree` for the same identity as read-only JSON (`project_id`, `project_path`, `project`, `cwd`, `worktree_path`). This stdlib-only entry point does not open the index or load conversation data. It rejects failed Git lookups when repository metadata is present instead of misclassifying a checkout as a non-Git folder; ordinary non-Git folders remain supported. Pi's private project-context loader and the shared Claude hook use this resolver rather than maintain their own worktree rules.

Session rows retain `project_id` (the repository's absolute common Git directory with a `git:` prefix, or a `dir:` folder identity), `project_path` (canonical repository location, normally the main checkout), `project` (its display name), `worktree_path` (actual checkout root), and `cwd` (original starting folder). Group SQL project counts by `project_id`, not `project`. Snapshot capture still checks the exact source worktree.

`find --project` and `footprint --project` accept a name prefix or exact canonical project path (absolute or `~/...`); use the path to disambiguate same-name projects. Find candidates include `session.project_path`. Backfill's `--project` keeps exact, case-insensitive name matching and also accepts exact canonical paths; persisted corrections survive reparsing a deleted worktree.

For existing sessions, the [historical project backfill](docs/project-identity-backfill.md) applies reviewed exact-path mappings with a database backup. It preserves known legacy locations without inventing unavailable starting directories.

## Evidence retrieval

Use the installed `session-search` skill and CLI `--help` as the canonical LLM operating surface. README stays intentionally brief for adopters/maintainers.

The deterministic workflow is:

1. `query` for counts, rankings, aggregates, and custom SQL; `query --schema` prints a curated LLM-oriented table/reference guide.
2. `find` for compact JSON Evidence Find candidates with Inspection References, summaries, and match metadata — no evidence text or broad artifact inventories.
3. `inspect` for scoped Evidence Inspect packets from selected refs. `inspect --ref session/<id>` works without `--q` to return generated artifact metadata and subagent refs; add `--q` for query-focused Evidence Snippets.

From the terminal:

```bash
uv run cli.py find --topic "token refresh" --limit 5
uv run cli.py find --mutated "etc/prd" --project session-index          # file conversation history by session
uv run cli.py find --mutated "etc/prd" --mutation-mode event            # exact File Mutation rows
uv run cli.py find --skill review --project session-index
uv run cli.py inspect --ref session/pi:abc
uv run cli.py inspect --ref skill/pi:abc/1
uv run cli.py inspect --ref session/pi:abc --q "token refresh"
uv run cli.py inspect --ref tool/pi:abc/12
uv run cli.py query --schema
uv run cli.py status
```

Copy a `ref` or `inspect_refs.primary` value unchanged into `inspect` to retrieve bounded Evidence Packets with artifact metadata, locators, and Evidence Snippets.

## Manage sessions

Run `uv run cli.py manage` from the repository, or `uv run ~/.pi/agent/skills/session-search/scripts/manage.py` from any directory.

The full-screen terminal browser shows a compact session list beside the selected session’s preview. In narrower terminals, it stacks the list and preview. It uses readable local dates, a visible selection, and color accents. `NO_COLOR` disables colors.

The preview names the session's git branch unless it is `main` or `master`. Press `y` to copy the command that resumes the session in its own harness to the macOS clipboard: `claude --resume <id>`, `pi --session <id>`, or `codex resume <id>`, preceded by `cd <directory> &&` when the directory the session ran in is recorded. Resuming needs the harness's raw session log, which Claude Code deletes after `cleanupPeriodDays`; when the log is gone, `y` is not offered and the transcript remains readable.

Below the summary, the preview shows the first two and last two user messages, with a count of omitted messages between them. Sessions with four or fewer messages show each once. Each message is limited to three wrapped lines, with an ellipsis when truncated; open the transcript for the full text.

Results form one continuous list that scrolls a row at a time. Search and filters cover the full inventory. The header shows the search, active filters, and sort order, each next to its key. The list heading shows the selected position and the result count. Each row's subtitle includes user and assistant message counts after the provider, for example `Pi · 3 user / 8 asst`; `?` means the count is unknown.

Press `/` to enter search terms. Press Enter to apply them or Esc to cancel. Every search term must match somewhere in the indexed headlines, summaries, user messages, project names, file paths, or canonical/native session IDs. Partial words match. If the current filters return no exact matches, the search shows deterministic, typo-tolerant near matches. It also searches Side Chat headlines, Focused Content, questions and answers, but not raw transcripts or main-session assistant messages. The parent preview shows matching excerpts and child headlines, marking matching Side Chats, and the agent types of its Subagent Runs.

Press `f` to open the filter picker. It opens with Project selected. Type part of a project or group name, or a path, then press Enter to apply the filter and return to the session list. Choose All projects, a `Group: <name>` entry, or one individual project. Groups come from `~/.pi/agent/project-context.json`, using the same canonical-path membership rules as recent context; for example, `Group: synapto-systems` includes conversations across its configured projects. Group and individual-project selection replace each other, while other filters and sorting still apply. An individual project includes all its linked worktrees. Same-name projects have canonical paths in their labels so they remain distinguishable.

Use Tab or Shift+Tab to switch between these categories:

- project
- local session-start date
- provider
- visibility
- More, which contains Substance Band

The date category includes presets and an inclusive custom range. Unknown substance is separate from Low-value.

Each choice applies immediately, so there is no separate Apply step. Press Esc to cancel the current choice. When you are entering custom dates, press Esc to return to the date choices without applying changes.

An asterisk marks the applied value, while the highlight marks the current candidate. Choose All/Any to clear one category. To clear all filters while keeping the search and sort settings, press Ctrl+R inside the picker.

From the session list, press `?` to open detailed help.

Press Enter to open the selected session's Clean Transcript. The reader shows its headline, project, date, provider, and absolute path above the conversation. The preview heading and the reader's top row also show the session's Substance Band once it has been assessed. Opened from a search, it starts at the first line containing your search words (all of them, else any) and highlights them. Use ↑/↓ or j/k to scroll a line; Shift+↑/↓, PgUp/PgDn, ←/→ or Space to page; and Home/End or g/G to jump to the beginning or end. Your messages sit on a shaded band; assistant messages render their Markdown the way Pi does (headings, lists, quotes, code, tables, emphasis, and links), while tool calls stay muted. Press `c` to copy the transcript's absolute path to the macOS clipboard, or `y` to copy the session's resume command. Running inside Ghostty on macOS, `t` resumes the session in a new tab of the front Ghostty window; the tab's shell stays open after the agent exits. The first use may ask you to allow automation of Ghostty. When the session has Side Chats or Subagent Runs, the hint row shows their counts: press `s` to pick a Side Chat or `a` to pick a Subagent Run, and read it in the same view, where `c` copies its path. Esc returns one level, from a Side Chat or Subagent Run to its session's transcript and then to the list, without losing your session selection, filters, or preview position. Missing transcripts and clipboard failures appear in the reader; they do not prevent returning.

Press `s` to change the sort order. Automatic sorts by newest first while browsing and by best match while searching. You can also choose newest, oldest, best match during search, or substance first. Substance sorting orders sessions by substantial, useful, unknown, and low-value. Within each band, it shows the newest sessions first.

Use these controls:

- ↑/↓ or j/k to select the previous or next session.
- Shift+↑/↓ (or Option/Ctrl+↑/↓, ←/→, p/n) to jump one screen of sessions.
- Enter to open the selected session's transcript.
- y to copy the command that resumes the session in Claude Code, Pi, or Codex.
- / to search; f for filters; s for sorting.
- c to reset search, filters, and sorting; ? for keyboard help.
- Tab in the session list to switch between all and hidden sessions, keeping other filters.
- h to hide or unhide a session.
- d to open the deletion confirmation.
- q to quit.
- PgUp/PgDn to scroll the preview.
- r to refresh the list.

Press y to confirm deletion; Esc or n cancels. Run the browser in an interactive terminal at least 60 columns by 24 rows.

- **Hide from recents** preserves all data and search access. It excludes the session from future recent context for the current project, project group, and other projects. The flag survives indexing refreshes. It does not remove context already injected into an open conversation or prevent deliberate retrieval.
- **Delete** requires confirming with y. It removes the database entry, indexed facts, and owned generated artifacts, regardless of the low-value pruning rules. Raw transcripts, shared artifacts, and files outside generated storage remain. There is no undo or deletion exclusion record. Hooks or backfills can re-index preserved raw transcripts. If owned-artifact removal fails, the database entry remains for retry. Files already removed are not restored.

## Off-site backup

`just backup` uploads an encrypted copy of the database and transcripts to a Cloudflare R2 bucket, and `just restore` brings it back on a new machine. See [docs/backup.md](docs/backup.md) for setup, backup, and restore steps.

## Current session lookup

Inside an active Claude Code, Pi, or Codex runtime that exposes exact session identity, the `current` command identifies the conversation running that command:

```bash
uv run cli.py current          # Canonical Session ID
uv run cli.py current --path   # deterministic Clean Transcript artifact path; warns if missing
uv run cli.py current --cleaned-paths # Clean Transcript + Tool Log paths with existence status
uv run cli.py current --native # provider-native session ID
uv run cli.py current --json   # full current-session metadata
```

In Pi TUI, use the `.pi`-owned `/current-session` command to display the active Current Session metadata in a transient, user-only focused display. It is not sent to the model and does not append chat/session history. While the display is focused, `c` copies the exact Clean Transcript path to the clipboard without closing the display, even if the artifact is still missing. Opening the display automatically runs a full indexing pass for the current snapshot, with an animated Pi spinner until it finishes; artifact statuses update if the display remains open. `Ctrl+R` runs another pass when no refresh is in progress. Automatic Pi shutdown queues equivalent final stages through the detached coordinator. The CLI remains the terminal/API-oriented interface.

In Codex, use `$current-session`. The dedicated skill runs the focused `--cleaned-paths` output and returns only the absolute Clean Transcript and Tool Log paths with `[exists]` or `[missing]` status.

`current --json` uses Session Index terminology:

- `session_id` — Canonical Session ID: `cc:<16-hex>`, `pi:<16-hex>`, or `codex:<16-hex>`. Explicit Pi worktree continuations retain the original indexed identity; independent sessions derive it from the provider and full native ID.
- `native_session_id` — provider-native session ID without Session Index namespacing.
- `source` — provider source, currently `claude`, `pi`, or `codex`.
- `source_path` — raw provider Source Transcript path.
- `transcript_path` — generated Clean Transcript Markdown artifact path.
- `tool_log_path` — generated Tool Log Markdown artifact path.
- `source_path_exists`, `transcript_exists`, `tool_log_exists` — whether those paths exist at command time.
- `transcript_written_at`, `tool_log_written_at` — optional UTC filesystem last-written timestamps for generated artifacts when the Clean Transcript or Tool Log file exists; Source Transcript mtimes are not exposed as indexing timestamps.
- `resolution_method` — current resolver, `session_index_env`.
- `leaf_id` — optional Pi leaf metadata when available; it traces the active Pi branch but does not affect session-level artifact paths.

The Session Index-owned runtime environment contract is:

| Variable | Required | Meaning |
|----------|----------|---------|
| `SESSION_INDEX_SESSION_ID` | yes | Native-derived identity key; `current` resolves explicit Pi continuation ownership for generated artifacts |
| `SESSION_INDEX_NATIVE_SESSION_ID` | yes | Provider-native session ID |
| `SESSION_INDEX_SOURCE` | yes | Provider source (`claude`, `pi`, or `codex`) |
| `SESSION_INDEX_SOURCE_PATH` | yes | Raw provider Source Transcript path |
| `SESSION_INDEX_LEAF_ID` | no | Optional Pi leaf metadata |

`SESSION_INDEX_*` variables are the public contract and take precedence. Claude-native environment can be used as compatibility input when it identifies one exact Claude source transcript. Codex compatibility uses `CODEX_THREAD_ID` and requires exactly one matching rollout under the active or archived Codex session directories.

`current` does not require an indexed session row. For Pi, it consults recorded explicit transfers to resolve the indexed owner while retaining the active raw native ID and source path. It derives `transcript_path` and `tool_log_path` from the Canonical Session ID using the standard artifact paths under `~/.session-index/transcripts/`, so it can work before full indexing has completed. Because those paths can be deterministic before the artifacts are written, `current --path` prints the path on stdout and warns on stderr when the Clean Transcript file does not exist yet; use `current --json` when callers need machine-readable existence flags.

If runtime identity is missing or inconsistent, `current` exits non-zero with a clear error. It does not guess from the latest session, focused terminal, or database recency. Subagent transcript paths are out of scope for v1; `current` returns only the main session artifact paths.

## Add to global agent instructions

For Claude Code, add to `~/.claude/CLAUDE.md`. For Pi, add to `~/.pi/agent/AGENTS.md` if you want an explicit reminder beyond the installed skill metadata:

```markdown
## Past Conversation Reference

Recent same-project sessions and selected high-signal cross-project sessions are
already in context when session-index is installed. For anything absent — older
sessions, omitted projects, or specific topic lookups — use the session-search skill.
Invoke it proactively when the user references past work or decisions not listed in
recent context. Do NOT read raw JSONL files.
```

## Important: raw session cleanup

Claude Code may delete JSONL logs after `cleanupPeriodDays` (default: 30 days). Pi session files remain under `~/.pi/agent/sessions/` unless deleted. Codex rollout JSONL files live under `~/.codex/sessions/` and `~/.codex/archived_sessions/`; `~/.codex/session_index.jsonl` and `~/.codex/state_5.sqlite` provide metadata but are not the Source Transcript. The session-index DB, cleaned transcripts, and generated tool logs persist independently, so indexed data survives raw-log cleanup/deletion. Cleaned transcripts intentionally omit detailed tool calls; use the `.tools.md` artifact when debugging commands, tool parameters, or returned results.

## CLI Commands

| Command | Description |
|---------|-------------|
| `manage` | Search, filter, and sort conversations in a scrolling list with previews; confirmed deletion and hide/unhide from recent context |
| `current [--path\|--cleaned-paths\|--native\|--json]` | Show the exact active runtime session or its canonical generated paths |
| `query "SELECT ..." [--json] [--limit N] [--schema]` | Read-only SQL for counts, rankings, aggregates, and custom grouping; `--schema` prints a curated fact-table reference + examples |
| `find [--topic TEXT] [--tool NAME] [--skill NAME] [--mutated PATH] [--subagent NAME] ...` | Compact JSON Evidence Find candidates with Inspection References, summaries, and match metadata; no evidence text or broad artifact inventories |
| `inspect --ref REF [--q TEXT] [--max-snippets N]` | JSON Evidence Packets with generated artifact metadata and scoped Clean Transcript, Tool Log, or Subagent Run Evidence Snippets |
| `backfill [--source claude\|pi\|codex\|all] [--force] [--prune] [--project NAME_OR_PATH] [--session ID] [--with-summary]` | Process JSONL files; deterministic artifacts/facts by default; `--with-summary` also regenerates LLM summaries and Session Headlines |
| `status [--fix]` | Index stats + integrity check; `--fix` repairs dangling paths and orphans |

`find --mutated` is file conversation history by default: it returns one session-collapsed candidate per Canonical Session ID, with representative matching paths and related tool refs for drill-down. Use `find --mutated PATH --mutation-mode event` for exact File Mutation audit rows. Raw SQL over `file_mutations` remains available for custom aggregates and exact lists, for example: `SELECT DISTINCT path FROM file_mutations WHERE session_id='SESSION_ID' ORDER BY path;`. `files_touched` remains broad search metadata and may include reads/searches.

`find --skill NAME` uses the canonical `skill_invocations` table and returns `skill/<session_id>/<sequence>` refs. SQL audits should aggregate `skill_invocations.skill_name`, not `tool_calls`, because Skill Invocations may originate from slash commands, Pi skill envelopes, provider Skill tools, or exact `SKILL.md` reads.

## Data locations

- Database: `~/.session-index/sessions.db`
- Clean transcripts: `~/.session-index/transcripts/{session_id}.md`
- Tool logs: `~/.session-index/transcripts/{session_id}.tools.md`
- Logs: `~/.session-index/logs/session-index.log`
- Claude source JSONL: `~/.claude/projects/{encoded_path}/{native_session_id}.jsonl`
- Pi source JSONL: `~/.pi/agent/sessions/--<cwd>--/<timestamp>_<uuid>.jsonl`
- Codex source JSONL: `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`
- Codex archived source JSONL: `~/.codex/archived_sessions/rollout-*.jsonl`
- Codex metadata: `~/.codex/session_index.jsonl`, `~/.codex/state_5.sqlite`
- Active refresh jobs/state: `~/.session-index/refresh-jobs/{source}/{session-id}/`

## Historical references

Generated text rewrites recognized historical artifact paths and Inspection References while preserving native IDs and provider-owned paths. The `~/.session-index/reference-ids.json` file stores the 12-to-16-character mapping used for this rewriting, so keep it with the indexed store. This file is not a lookup-alias registry, and the process does not create old-path symlinks or legacy canonical-ID lookup aliases. Unknown historical references remain unchanged, and provider-native lookup remains available.

## Reset data

To wipe the database and transcripts and start fresh:

```bash
rm ~/.session-index/sessions.db
rm -rf ~/.session-index/transcripts/
```

Then run:

```bash
uv run cli.py backfill --source all
```
