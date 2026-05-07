# Archive

This directory stores code and data moved out of the active project layout.

## Active code kept in `code/`

- `movie`
- `new_economist`
- `shared`

## Archived code moved to `archive/code/`

- `FULL`
- `info`
- `save`
- `utils`
- `vcs`
- `data`
- `experiments`

These modules were part of older workflows and are not referenced by the current
`movie` / `new_economist` execution path.

## Archived data moved to `archive/data/`

- `backup`
- `source_legacy`

`source_legacy` contains the old top-level `KoodoReader-Note-*.csv` exports and
`reference.mp3`. Active source data remains in:

- `data/source/movie`
- `data/source/economist`

## Runtime data now kept outside code

The active Economist workflow keeps its generated/runtime files under:

- `data/new_economist`
