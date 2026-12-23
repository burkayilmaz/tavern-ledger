# tavern-ledger

A data-driven text RPG in Python: you inherit a creaky tavern, a small stock of ale and
stew, and a **300-gold debt** due in seven nights. Serve customers, survive brawls and
cellar goblins, and pay off the deed before the landlord comes knocking.

> 🚧 Project is under active development. Game systems are being added incrementally.

## Why this project

A small, fun side project to practise software engineering outside of pipelines:

- **Data-driven content** — items, enemies and encounters live in JSON, separate from code
- **Deterministic engine** — seeded RNG, weighted event deck and reproducible combat
- **State + persistence** — SQLite save slots with schema versioning and full RNG state
- **Terminal UX** — a polished CLI built with `rich`
- **Tested** — pytest suite for content validation, engine rules, combat, saves and CLI

## Planned stack

| Layer | Tool |
|---|---|
| Language | Python 3.12 |
| CLI | `rich` |
| Content | JSON loaded and validated at startup (`src/tavern_ledger/data/content.json`) |
| Persistence | SQLite (stdlib `sqlite3`) with versioned save payloads |
| Quality | pytest, Ruff, GitHub Actions |

## Roadmap

- [ ] Project scaffold, tooling and docs
- [ ] Content models, validator and bundled tavern content
- [ ] Deterministic engine: event deck, choices, effects, night loop, win/lose
- [ ] Turn-based combat with attack / defend / item / flee
- [ ] SQLite save slots with schema versioning and RNG state
- [ ] Rich CLI with interactive play, slots and inspect commands
- [ ] Tests + GitHub Actions CI
- [ ] README with gameplay guide, screenshots and design notes

## License

[MIT](LICENSE)
