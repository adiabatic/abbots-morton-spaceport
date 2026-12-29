# Abbots Morton Spaceport

A pixel-font pair (mostly) for [Quikscript][]. Available as a sans-serif version or a monospace version.

Want to see what it looks like? Look at [its demo website][demo].

[departure mono]: https://departuremono.com/
[quikscript]:     https://www.quikscript.net/
[demo]:           https://adiabatic.github.io/abbots-morton-spaceport/

You can get a copy of the latest .otf and .woff2 files from [the Releases page][r].

If you’d like this in a non-pixel version, keep your eye on [Abbots Morton][am].

[r]: https://github.com/adiabatic/abbots-morton-spaceport/releases
[am]: https://github.com/adiabatic/abbots-morton

## Usage

This font comes in two-and-a-half variants:

- monospace (Abbots Morton Spaceport **Mono**) — bundles [Departure Mono][]
- proportional (Abbots Morton Spaceport **Sans**)
  - unligated (Abbots Morton Spaceport Sans **Junior**)
  - ligated (Abbots Morton Spaceport Sans **Senior**) — but it has bugs in addition to its [Known issues](#known-issues) below

You’ll definitely need to:

- set your fonts to multiples of 11 pixels (unless you’re targeting print exclusively)

### Font sizing

For pixel-perfect rendering on a screen, you’ll want to limit yourself to font sizes that are multiples of 11 **pixels**.

On the other hand, if you’re aiming for print (in, say, Word or Typst), you don’t really need to care about pixel alignment if your target is a 600 DPI laser printer.

### Loading the fonts

Abbots Morton Spaceport **Mono** bundles the whole of [Departure Mono][], but for the soft hyphen, which apps draw themselves — Latin, Greek, Cyrillic, eastern-European diacritics, punctuation, symbols, and all of Departure Mono’s OpenType features (small caps, fractions, super- and subscripts, combining-mark positioning, and the rest) — right alongside the Quikscript letters. You don’t need any companion font with it.

Abbots Morton Spaceport **Sans** is proportional and sticks to Latin, Quikscript, and Shavian. If you want Greek, Cyrillic, or a wider range of diacritics while using Sans, you’ll need to pair it with a fallback font like Abbots Morton Spaceport _Mono_.

#### CSS

```css
/* Optional — only worth loading as a fallback if you’re using Abbots Morton Spaceport Sans */
@font-face {
  font-family: 'Departure Mono';
  src: url('…/DepartureMono-Regular.woff2') format('woff2');
}

/* Pick Junior, Senior, or both. You’ll probably want the matching `-Bold.woff2` file, too. */
@font-face {
  font-family: 'Abbots Morton Spaceport Sans Junior';
  src: url('…/AbbotsMortonSpaceportSansJunior-Regular.woff2') format('woff2');
  font-weight: 400;
}

@font-face {
  font-family: 'Abbots Morton Spaceport Sans Junior';
  src: url('…/AbbotsMortonSpaceportSansJunior-Bold.woff2') format('woff2');
  font-weight: 700;
}

@font-face {
  font-family: 'Abbots Morton Spaceport Mono';
  src: url('…/AbbotsMortonSpaceportMono-Regular.woff2') format('woff2');
  font-weight: 400;
}

@font-face {
  font-family: 'Abbots Morton Spaceport Mono';
  src: url('…/AbbotsMortonSpaceportMono-Bold.woff2') format('woff2');
  font-weight: 700;
}

/* you probably know what selector you want already, but we’ll go with :root */
:root {
  /* For Abbots Morton Spaceport Sans, you want it in front, with a fallback behind it */
  font-family: 'Abbots Morton Spaceport Sans Junior', 'Abbots Morton Spaceport Mono', monospace;

  /* Abbots Morton Spaceport Mono stands alone — no fallback needed */
  font-family: 'Abbots Morton Spaceport Mono', monospace;

  /* <https://caniuse.com/?search=font-smooth> isn’t universally supported as of early 2026, but it might be as you read this, so go check */
  -webkit-font-smoothing: none;
  -moz-osx-font-smoothing: unset;
  font-smooth: never;
}
```

### [Typst][tf]

```typst
#set text(
    // For Abbots Morton Spaceport Sans Junior, you want it in front
    font: ("Abbots Morton Spaceport Sans Junior", "Abbots Morton Spaceport Mono"),
)
```

or:

```typst
#set text(
    font: "Abbots Morton Spaceport Mono",
)
```

[tf]: https://typst.app/docs/reference/text/text/#parameters-font

### Microsoft Word

If you’re using Sans and want to set a fallback font in Microsoft Word, you’ll likely need to do something involved and nerdy, like opening up a saved Theme (it’s a .zip file with XML files in it) and editing its long list of language-dependent fallback fonts. Ask an LLM to help you out here. Also ask it to help you convert sizes in pixels to sizes in points.

## Weights

Every family ships as a pair of static OTFs — a Regular and a Bold — for six files total:

- `AbbotsMortonSpaceportMono-Regular.otf` and `-Bold.otf`
- `AbbotsMortonSpaceportSansJunior-Regular.otf` and `-Bold.otf`
- `AbbotsMortonSpaceportSansSenior-Regular.otf` and `-Bold.otf`

The Bold variant is a half-pixel rightward overstrike of the Regular — every “on” pixel becomes 1½ pixels wide. This is totally fine if your text is set at 22px (instead of the bare-minimum 11px) or if you can assume that one CSS pixel is actually four device pixels, as is true for Retina-class displays (displays at 200% text zoom). In Senior and Junior, Bold’s Latin and Shavian letters also stand a pixel farther apart than Regular’s, which leaves a pixel and a half between them where they come nearest, where Regular leaves one.

## Variation selectors

In order to properly transcribe [The Manual][tm], I needed a way to force the display of alternate ·Utter and ·No. I also needed a way to force the display of a half-·Way. I settled on using [variation selectors][vs] instead of dedicating extra code points to get this sort of behavior in a vacuum. If you put VS1 (U+FE00) after an ·Utter or ·No, you’ll get the alternate look. If you put VS2 (U+FE01) after ·Way/·Pea/·Tea/·Day/·He/·Why/·Zoo in Sans Senior, you’ll get the half version instead.

For what it’s worth, variation selectors suppress joins on either side of a letter.

[tm]: ./reference/Quikscript%20Manual.pdf
[vs]: https://en.wikipedia.org/wiki/Variant_form_(Unicode)

## Stylistic sets

In order to exactly match the contents of [The Manual][tm] without peppering the HTML with zero-width joiners everywhere, I decided to add a number of OpenType stylistic sets to turn on and off behavior that only happened sometimes. They are:

- `ss03`: allow ·Tea to be joined to at the x-height as a full-size ·Tea (it stays full — descending to the baseline — when a following letter joins it there; otherwise the half ·Tea)
- `ss04`: allow ·It to join at the baseline on both sides at once, whatever the neighbors
- `ss05`: allow ·Tea to join at the baseline on both sides at once, whatever the neighbors
- `ss06`: use gapped ·Owe (open at the top) wherever ·Owe joins neither neighbor
- `ss07`: allow ·Owe·Day to join at the x-height
- `ss10`: break up all letters — no joins and no ligatures. More convenient than sprinkling ZWNJs.

**I make no guarantees that I’m going to keep these stylistic sets the same over multiple releases of this font**. If you use these yourself and upgrade your Abbots Morton Spaceport font files ever, you’ll need to read the FONTLOG to see if I’ve rejiggered any of these.

## Known issues

Abbots Morton Spaceport Sans **Senior** uses OpenType’s `curs` feature. While this is very much the obviously correct OpenType feature to use to join letters to one another as done in Quikscript, support for it in <abbr title="left-to-right, top-to-bottom">LTRTTB</abbr> scripts like Latin and Quikscript isn’t universal because so far, `curs` is only used in <abbr title="right-to-left, top-to-bottom">RTLTTB</abbr> scripts like Arabic and the one naturally-occurring <abbr title="top-to-bottom, left-to-right">TTBLTR</abbr> script, [Mongolian](https://en.wikipedia.org/wiki/Mongolian_script).

In my testing, AMSS Senior works fine in:

- current evergreen browser engines (WebKit (Safari), Gecko (Firefox), Blink (Chrome, Edge))
- Typst

It _should_ work fine in:

- anything that uses [Harfbuzz](https://github.com/harfbuzz/harfbuzz)

It does _not_ work in:

- Microsoft Word 365 (as of February 18, 2026)

## Contributing

[`HACKING.md`](./HACKING.md) covers building the fonts, testing them, and reviewing changes. Building needs [uv](https://docs.astral.sh/uv/), [Blood](https://github.com/anomalyco/blood), and about 20 GB of free memory. I’m not kidding about the free memory.

If you’re going to be running `git blame` (or just clicking around blame views) in this repo, run this once after cloning:

```sh
git config blame.ignoreRevsFile .git-blame-ignore-revs
```

That tells `git blame` to skip the revisions listed in [`.git-blame-ignore-revs`](./.git-blame-ignore-revs) so each line’s blame points at whoever last touched it for real instead of at the reformat commit. GitHub’s blame view honors this file automatically.

Also run this once after cloning to install the pre-push hook that keeps unformatted Python out of the repo:

```sh
uv run pre-commit install
```

On every `git push`, the hook runs `black --check` on the Python files the pushed commits change. If anything would be reformatted, the push is aborted; run `make prettier` to fix it, commit the result, and push again.

## Licensing

SIL OFL 1.1 for the font files themselves, and MIT for everything else.

## Acknowledgements

- [Helena Zhang](https://departuremono.com/) — Inspiration, more than a few directly-copied glyphs, several lightly-changed glyphs, and a handful of glyphs I just drew myself that amusingly happened to look exactly like DM’s
- [Brad Neil](https://friedorange.xyz/) — Design critique
- Kim Slawson for [his bold mockup for Departure Mono](https://github.com/rektdeckard/departure-mono/issues/17#issuecomment-2863240009)
- anyone who’s ever written about fontmaking in public on the Internet — your discussions have been the wind beneath my LLMs’ wings
