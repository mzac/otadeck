# Contributing

Thanks for helping! OTADeck aims to stay **small and simple**: watch live TV, up to four at once, with a guide. Features that add setup steps or settings need a strong reason.

1. Open an issue first for anything bigger than a bug fix.
2. Develop against the fake tuner. See [docs/development.md](docs/development.md).
3. Before opening a PR:
   ```bash
   black backend tests && pytest
   cd frontend && npm run build
   ```
4. Check UI changes on a phone-sized screen and in both themes.
5. Keep PRs focused, and update the docs and `CHANGELOG.md` when behaviour changes.
