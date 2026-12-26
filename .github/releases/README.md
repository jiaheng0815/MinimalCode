# Release notes

One file per tag: `v<version>.md`. The body is the user-facing part of the
matching `CHANGELOG.md` section (the `### 测试` section is dropped), plus a link
to the changelog. `v0.4.0.md` is written by hand because the changelog folds
that release into the 0.5.0 section.

Create the GitHub releases in tag order:

```bash
for version in 0.1.0 0.2.0 0.3.0 0.4.0 0.5.0 0.6.0 0.7.0 0.8.0 \
  1.0.0 1.1.0 1.2.0 1.3.0 1.3.1 1.3.2 1.4.0 1.4.1 1.4.2 1.4.3 \
  1.5.0 1.5.1 1.5.2 1.5.3 1.5.4 1.6.0 1.7.0 1.8.0 1.8.1 1.9.0 1.10.0 1.10.1 1.11.0 1.11.1 1.11.2 1.11.3 1.12.0 1.13.0 1.14.0; do
  gh release create "v$version" \
    --title "$version" \
    --notes-file ".github/releases/v$version.md" \
    --verify-tag
done
```

`gh release create` fails when a release already exists, so the loop is safe to
re-run after a partial publish. Add `--latest` only to the newest version; older
releases stay non-latest.

Releases from 1.14.0 also carry the license documents and the SBOM as assets:

```bash
python scripts/sbom.py --output sbom.cdx.json
gh release create "v$version" \
  --title "$version" \
  --notes-file ".github/releases/v$version.md" \
  --verify-tag --latest \
  NOTICE sbom.cdx.json
```

`NOTICE` and `sbom.cdx.json` are generated from the tagged tree; the SBOM lists
the Work and its runtime dependency with versions taken from the same checkout.
Older releases predate the custom license and do not get these assets
retroactively.

To regenerate the notes for every version that still has a changelog section,
walk `CHANGELOG.md` headings (`## <version>`), keep everything except
`### 测试`, and append the link line. Do not edit a released note in place to
change history; add a correction to the next release instead.
