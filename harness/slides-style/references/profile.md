# The Profile: Who Is Giving the Talk

The title, acknowledgements and summary slides carry the same personal
details every time. Those details are the author's, not the skill's, so
they live outside this public repository, in the author's **private
profile**, a git repository shared by every skill that needs personal data
(one folder per skill: `co-writer/`, `slides/`). This skill reads its
`slides/` folder.

## Finding It

Run, before building or reviewing a deck:

```bash
python3 scripts/profile.py
```

It prints where everything is, then the profile's values:

| Key | What |
|---|---|
| `source` | `private` (the author's profile was found) or `example` (it was not; placeholders stand in) |
| `profile` | the `profile.json` in use |
| `template_backup` | the copy of the template deck's files |
| `assets` | the folder of logos, headshots and hero images, or `None` |

Lookup order: `$RESEARCH_HARNESS_PROFILE/slides/` (default
`~/.research-harness/profile/slides/`), else this skill's
`assets/profile.example.json`. The assets folder is `$SLIDES_STYLE_ASSETS`
if set, else `assets/` in the private profile, else
`~/.config/slides-style/assets/` (where versions before 0.5.0 kept it).

**With `source: example`**, say once in the reply that no private profile
was found, build the deck with the bracketed placeholders left for the
author to fill, and point to the setup below. Never invent a name, email,
affiliation or logo.

## Setting It Up

```bash
bash scripts/install.sh --profile git@github.com:<you>/<your-profile-repo>.git
# or a local checkout:
bash scripts/install.sh --profile /path/to/your-profile-repo
```

The installer clones or links it at `~/.research-harness/profile`. A new
profile repository needs only the `slides/` folder below; start it from
`assets/profile.example.json`.

```
slides/
├── profile.json
├── claude-slides-template/   the template deck's files (optional backup)
├── assets/
│   ├── manifest.json
│   ├── logos/      affiliation and funder logos
│   ├── people/     collaborator headshots
│   └── heroes/     hero images for title slides
└── evidence.md               optional: what the author's own decks show
```

## `profile.json`

```json
{
  "name": "Ada Example",
  "name_line": "Ada Example",
  "email": "ada@example.org",
  "website": "https://example.org",
  "affiliation": "Example University",
  "title_logos": ["logo/example-university"],
  "funder_logos": ["logo/example-foundation"],
  "fellowship": "Ada Example is supported by the Example Foundation.",
  "closing": ["Thanks for your attention!", "Questions?"],
  "claude_slides_template": {
    "url": "https://claude.ai/artifact/<id>",
    "backup": "claude-slides-template/",
    "assets": {"logo/example-university": "<asset id>", "font/latin-modern-math": "<asset id>"}
  }
}
```

- `name_line` is what the title slide prints; it may add the name in a
  second script (two `<p>` elements side by side, the second in the
  matching Noto face, as `references/slide-types.md` describes).
- `title_logos` and `funder_logos` are keys into the assets manifest, in
  slide order: the title slide's logo row and the acknowledgements' funder.
- `fellowship` is the funding sentence under the funder logo; empty means
  none.
- The summary slide appends "Contact: <email>" to `closing`.
- `claude_slides_template` points at the author's template deck: its
  `url`, the `backup` of its files (relative to `slides/`), and the ids of
  the assets it holds, so a new deck copies them server-side
  (`references/claude-slides.md`). Without a `url`, decks start from the
  backup files instead.

Change the values when an affiliation or address changes; every deck after
that follows.

## The Assets Folder

`manifest.json` maps keys to files and, for people, to the caption:

```json
{
  "logo/example-university": {"file": "logos/example-university.png"},
  "person/grace-hopper": {"file": "people/grace-hopper.jpeg",
    "name": "Grace Hopper", "role": "Rear Admiral",
    "institution": "US Navy"},
  "hero/survey-map": {"file": "heroes/survey-map.png",
    "alt": "Map of galaxies, colour by redshift"}
}
```

Keys are `logo/…`, `person/…` and `hero/…`. To use one, read its `file`
from the manifest, upload that file to the deck as an asset, and place it by
the `/_blob/` url the upload returns; a person's `name`, `role` and
`institution` fill the headshot caption. A machine without the folder can
still build a deck: a template deck already carries its logos, and missing
headshots or heroes stay as named placeholders in the reply.

Roles go out of date: check a person's `role` and `institution` before a
talk. Add an asset by copying the file into the folder and adding its line
to the manifest, then commit it to the private profile, never to this
repository.

## The Claude Slides Template

When the profile has a template `url`, a new deck copies the template's
assets server-side instead of uploading them again
(`references/claude-slides.md`, "Starting a Deck from the Template"). Other
files a deck needs (a hero image, headshots, figures) are uploaded to the
new deck and placed by the `/_blob/` url the upload returns.

When the profile's logos or affiliation change, change the template deck to
match, then its backup in the private profile and these ids. The public
`assets/claude-slides-template/` is the same deck with every personal
detail a bracketed placeholder: it is the starting point for an author who
has no template deck yet.
