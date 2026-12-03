# Asks each Windows shaper whether it gives a nested contextual lookup the glyphs outside the outer rule's input, and whether it shapes the built font as HarfBuzz's own shaper does.
# It shapes the kit's fonts with HarfBuzz's hb-shape.exe, whose "directwrite" and "uniscribe" shapers hand the text to those engines.
# It installs nothing and changes nothing; it writes results.txt beside this script.
#
#   powershell -ExecutionPolicy Bypass -File .\windows_check.ps1 -HbShape C:\path\to\hb-shape.exe
#
# README.txt says where hb-shape.exe comes from and what to send back.

param(
    [Parameter(Mandatory = $true)][string]$HbShape,
    [string[]]$Shapers = @("directwrite", "uniscribe", "ot")
)

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$report = New-Object System.Collections.Generic.List[string]
function Say([string]$line) {
    $script:report.Add($line)
    Write-Host $line
}

$available = @(& $HbShape --list-shapers)
$version = @(& $HbShape --version)
Say ("hb-shape: " + $version[0])
Say ("shapers in this hb-shape: " + ($available -join ", "))
Say ("system: " + [System.Environment]::OSVersion.VersionString)
$running = @($Shapers | Where-Object { $available -contains $_ })
foreach ($shaper in $Shapers) {
    if ($available -notcontains $shaper) { Say "SKIPPED: this hb-shape has no '$shaper' shaper" }
}

# Part 1: the small test fonts. Each row of cases\cases.tsv is a font, a text and the glyph names a shaper should give.
Say ""
Say "== Part 1: test fonts =="
$tally = @{}
$casesDir = Join-Path $here "cases"
$fontsDir = Join-Path $casesDir "fonts"
foreach ($line in Get-Content (Join-Path $casesDir "cases.tsv")) {
    $name, $group, $text, $unicodes, $want = $line -split "`t"
    $font = Join-Path $fontsDir ($name + ".ttf")
    $results = @()
    foreach ($shaper in $running) {
        $out = @(& $HbShape "--shapers=$shaper" "--features=calt" "--no-positions" "--no-clusters" "--unicodes=$unicodes" $font 2>&1)
        $got = (($out | ForEach-Object { "$_" }) -join " ").Trim().Trim("[", "]")
        if ($want -eq "-") { $verdict = "n/a" }
        elseif ($got -ceq $want) { $verdict = "ok" }
        else { $verdict = "WRONG" }
        $key = "$shaper / $group / $verdict"
        if (-not $tally.ContainsKey($key)) { $tally[$key] = 0 }
        $tally[$key]++
        $results += "$shaper=$got [$verdict]"
    }
    Say ("{0,-24} {1,-20} want={2,-28} {3}" -f $name, $text, $want, ($results -join "  "))
}
Say ""
Say "Part 1 totals (shaper / group / verdict):"
foreach ($key in ($tally.Keys | Sort-Object)) { Say ("  {0}: {1}" -f $key, $tally[$key]) }

# Part 2: the built font over real\texts.txt, in each feature setting of real\features.tsv. HarfBuzz's own shaper (ot) is the reference, and each other shaper's row counts the texts it gives the reference's glyph names.
Say ""
Say "== Part 2: the built font, each shaper against ot =="
$realDir = Join-Path $here "real"
$texts = Join-Path $realDir "texts.txt"
$font = Join-Path $realDir "NestedLookupKit.otf"
foreach ($line in Get-Content (Join-Path $realDir "source.txt")) { Say ("font: a copy of " + $line) }
$reference = @{}
foreach ($shaper in (@("ot") + @($running | Where-Object { $_ -ne "ot" }))) {
    if ($available -notcontains $shaper) { continue }
    foreach ($line in Get-Content (Join-Path $realDir "features.tsv")) {
        $label, $features = $line -split "`t"
        $shapeArgs = @("--shapers=$shaper", "--no-positions", "--no-clusters", "--text-file=$texts")
        # DirectWrite applies only the features it is handed once it is handed any, so features.tsv names calt and ccmp, which hold the rules under test, beside each stylistic set. A "-" asks for none and leaves the shaper its defaults.
        if ($features -ne "-") { $shapeArgs += "--features=$features" }
        $names = @(& $HbShape @shapeArgs $font 2>&1 | ForEach-Object { "$_" })
        if ($shaper -eq "ot") {
            $reference[$label] = $names
            Say ("{0,-12} {1,-10} texts={2} (the reference)" -f $shaper, $label, $names.Count)
            continue
        }
        $want = @($reference[$label])
        $same = 0
        $first = ""
        $lines = [Math]::Max($names.Count, $want.Count)
        for ($i = 0; $i -lt $lines; $i++) {
            if ($names[$i] -ceq $want[$i]) { $same++ }
            elseif (-not $first) { $first = "line " + ($i + 1) + ": ot " + $want[$i] + " / " + $shaper + " " + $names[$i] }
        }
        Say ("{0,-12} {1,-10} texts={2} gives ot's glyph names on {3}" -f $shaper, $label, $names.Count, $same)
        if ($first) { Say ("    first difference, " + $first) }
    }
}

$resultsPath = Join-Path $here "results.txt"
Set-Content -Path $resultsPath -Value $report -Encoding UTF8
Write-Host ""
Write-Host "Wrote $resultsPath"
