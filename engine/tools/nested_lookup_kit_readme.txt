Nested contextual lookup check for Windows shapers
==================================================

What this checks: whether Windows' text shapers, DirectWrite and Uniscribe, let a nested contextual lookup in a font's GSUB table read the glyphs before and after the outer rule's input, and whether they shape a font built on such lookups as HarfBuzz does. HarfBuzz and CoreText both let a nested lookup read those glyphs. The OpenType specification does not say whether a shaper must.

It installs nothing and changes nothing. It shapes the fonts in this folder with HarfBuzz's command-line tool, whose "directwrite" and "uniscribe" shapers hand the text to those engines, and writes results.txt in this folder.

Steps
-----

1. Download the newest harfbuzz-win64-<version>.zip from https://github.com/harfbuzz/harfbuzz/releases and unzip it anywhere. It holds hb-shape.exe. The one in version 15.2.0 has both shapers, and the script's first lines print the shapers yours has.

2. Unzip this kit anywhere.

3. Open PowerShell in the kit's folder and run:

     powershell -ExecutionPolicy Bypass -File .\windows_check.ps1 -HbShape C:\path\to\hb-shape.exe

   It takes a minute or two.

4. Attach results.txt to the GitHub issue, or paste it there.

What is in the kit
------------------

windows_check.ps1: the script.
cases\fonts\: small test fonts, each built to give a different glyph name when a nested lookup cannot read outside the outer rule's input.
cases\cases.tsv: one row a test: font, group, text, code points, expected glyph names.
real\NestedLookupKit.otf: the built font, renamed so that no shaper can draw from an installed copy of it.
real\source.txt: the name, version and SHA-256 of the build that font is a copy of.
real\texts.txt: random texts to shape with that font, one a line.
real\features.tsv: the feature settings to shape them under, one a line: a label, then the features hb-shape is asked for, or "-" for the shaper's defaults.

Reading the output
------------------

Part 1 prints one line a test with each shaper's glyph names and [ok] or [WRONG], then totals by shaper and group. The "control" group has no nesting: if directwrite gets its rows wrong, the test says nothing about nesting. Rows marked [n/a] are ZWNJ controls with no single right answer.

Part 2 shapes the built font over the texts in each feature setting. The "ot" rows are HarfBuzz's own shaper, the reference. Every other row says on how many of the texts that shaper gives the glyph names the reference gives, and shows the first text that differs when one does. Every directwrite count should equal the row's texts= number. A count near zero means the shaper did not run the rules under test, and the row says nothing.

A uniscribe count below texts= in part 2 is expected. Uniscribe differs from HarfBuzz on some texts for reasons that have nothing to do with nested lookups, and the font does not support it (GitHub issue #644). Part 1 and the directwrite rows of part 2 are what answer the question.
