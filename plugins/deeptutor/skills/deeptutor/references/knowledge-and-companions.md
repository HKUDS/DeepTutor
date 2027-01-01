# Knowledge Bases (RAG), EduHub Skills, Partners & Workspace Assets

Use this playbook to turn DeepTutor from a generic assistant into a **domain-grounded, personalized companion** backed by the user's own materials, community skills, and IM channels.

---

## 1. Knowledge Bases (RAG) & Retrieval Evaluation

Deep references: `docs-for-dev/AGENT_SETUP.md`, `docs-for-dev/KNOWLEDGE_MIGRATION.md`, `docs-for-dev/INDEXING_RECOVERY.md`.

### Prerequisites
1. `knowledge` and `parsing` modules ready (`deeptutor module list`).
2. An embedding model configured (`api_key_env`, never literal keys; custom `base_url` must be the full embeddings endpoint such as `https://api.openai.com/v1/embeddings`):
   ```json
   {
     "embedding": {
       "provider": "openai",
       "model": "text-embedding-3-small",
       "api_key_env": "OPENAI_API_KEY",
       "dimension": 1536
     }
   }
   ```
   Apply with `deeptutor config apply embedding.json --check && deeptutor config apply embedding.json`.
   *(Note: changing an existing KB's embedding model or dimension requires rebuilding that KB — always confirm with the user first.)*

### Build, Sync & Search
```bash
# Local files & directories
deeptutor kb create physics --doc ch1.pdf --doc ch2.pdf
deeptutor kb create papers --docs-dir ./papers
deeptutor kb add physics --doc ch3.pdf

# Live external sources (GitHub repos, web pages, offline Kiwix ZIM archives)
deeptutor kb add-github-source <kb_name> <repo_url>
deeptutor kb add-web-source <kb_name> <url>
deeptutor kb connect-kiwix <kb_name> <zim_or_url>
deeptutor kb list-sources <kb_name>
deeptutor kb sync <kb_name>

# Inspect, search & manage
deeptutor kb list --format json
deeptutor kb info physics
deeptutor kb search physics "Newton's third law" --mode hybrid --format json
deeptutor kb set-default physics
deeptutor kb delete physics --force                  # Irreversible; ask user first
```

### Quantitative RAG Benchmarking (`kb eval` & `kb eval-diff`)
Evaluate retrieval quality before/after changing chunking, documents, or embedding models using a JSONL QA dataset (`{"query": "...", "gold": ["..."]}` per line):
```bash
deeptutor kb eval physics --dataset qa.jsonl --top-k 5 --mode hybrid --save before.json
deeptutor kb eval-diff before.json after.json
```
Reports per-case and averaged `Recall@k`, `Precision@k`, `nDCG@k`, `MRR`, `MAP`, and `Hit@k`.

---

## 2. EduHub & Skills — 3 Ways to Discover, Inspect, and Install

DeepTutor skills use the open **Agent Skills** specification (`SKILL.md` + optional `references/` / `scripts/`). **EduHub** is DeepTutor's official open-source education skill registry (organized into 4 tracks: `academics`, `skills-interests`, `educators`, `companions`).

Your agent can find and use EduHub skills through **three complementary paths**:

### Path A — DeepTutor CLI (or Web UI "Import from EduHub")
```bash
deeptutor skill search "socratic"                    # Searches EduHub by default
deeptutor skill search "flashcards" --hub clawhub --limit 10
deeptutor skill install <slug>                       # Or clawhub:<slug>[@version]
deeptutor skill list                                 # Shows installed skills & hub provenance
deeptutor skill remove <name>
```

### Path B — Browse the Live Catalog on `deeptutor.info`
- Catalog UI: https://deeptutor.info/eduhub/ (and `/zh-cn/eduhub/`)
- Docs guide: https://deeptutor.info/docs/customize/eduhub/ and https://deeptutor.info/docs/customize/skills/

### Path C — Inspect Directly in the `HKUDS/DeepTutor` Repository (Local or Online)
Every published EduHub skill is checked directly into the official repository under `eduhub/skills/`:
```text
eduhub/skills/<owner-or-registry>/<skill-name>/
├── SKILL.md        # The full Agent Skills playbook (readable directly by any agent!)
├── eduhub.json     # Metadata card: name/name_zh, summary/summary_zh, category, tags, version, license
└── references/ ... # Optional supporting files
```
- **Official & curated namespaces**: `eduhub/skills/HKUDS/` (e.g. `deep-study-starter`) and `eduhub/skills/registry.official.deeptutor/` (tutoring, exam prep, scientific writing, study coaching, lesson planning, etc.), alongside community contributor namespaces.
- **Local checkout search**: scan `eduhub/skills/*/*/eduhub.json` or `SKILL.md` directly with `grep` / file search.
- **Online repo lookup (no local clone needed)**:
  - Browse `https://github.com/HKUDS/DeepTutor/tree/dev/eduhub/skills`
  - Or list/fetch via GitHub CLI/API:
    ```bash
    gh api "repos/HKUDS/DeepTutor/git/trees/dev?recursive=1" \
      --jq '.tree[].path | select(startswith("eduhub/skills/") and endswith("eduhub.json"))'
    ```
  - Read any skill's raw playbook at `https://raw.githubusercontent.com/HKUDS/DeepTutor/dev/eduhub/skills/<namespace>/<skill-name>/SKILL.md`. Because it follows standard Agent Skills format, compatible coding/study agents can also load or adapt it directly.

*(To publish a user's own skill to EduHub, load `.github/skills/content-contributor/SKILL.md`.)*

---

## 3. Partners (IM-Connected Learning Companions)

Partners connect DeepTutor personas and workspaces to messaging platforms (Feishu/Lark, WeChat, Telegram, Discord, Slack, Matrix, WhatsApp, QQ, DingTalk, WeCom, etc.).

- **Channel setup guides**: https://deeptutor.info/docs/channels/ (repo source: `docs/pages/<locale>/docs/channels/domestic/` and `international/`, plus field reference `docs/pages/en/docs/channels/schema.md`).
- **Source extra**: in a source checkout, install IM SDKs via `python scripts/install_extras.py partners` (or `matrix` / `matrix-e2e`).

```bash
deeptutor partner list
deeptutor partner create <id> -n "Physics Coach" -s "Socratic tutor persona..." [-m <model_id>]
deeptutor partner start <id>
deeptutor partner stop <id>
```

---

## 4. Workspaces, Memory, Notebooks, Sessions & Books

```bash
# Workspaces (isolated learning scopes)
deeptutor workspace show
deeptutor workspace set <workspace_id>
deeptutor workspace reset

# Hierarchical learning memory (L3 global profile/docs, L2 surface summaries, L1 traces)
deeptutor memory show [L3|L2|<doc_name>]
deeptutor memory clear [all|trace|<surface_name>] [--force]

# Notebooks (curated markdown notes reusable via --notebook-ref)
deeptutor notebook list
deeptutor notebook create "Linear Algebra Notes" --description "Key proofs & mistakes"
deeptutor notebook show <notebook_id> --format json
deeptutor notebook add-md <notebook_id> note.md --title "SVD intuition" --type solve
deeptutor notebook replace-md <notebook_id> <record_id> updated.md
deeptutor notebook remove-record <notebook_id> <record_id>

# Durable sessions
deeptutor session list --limit 20
deeptutor session show <session_id> --format json
deeptutor session open <session_id>                  # Resume in interactive REPL
deeptutor session rename <session_id> --title "SVD & Eigenvalues"
deeptutor session delete <session_id>

# Interactive Books (BookEngine maintenance; authoring/reading in Web UI)
deeptutor book list
deeptutor book health <book_id>
deeptutor book refresh-fingerprints <book_id>
```
