#Requires -Version 5.1
<#
  make-bills.ps1 — regenerate docs/bills/*.txt with tools/pe_attrib.py.

  The byte bill needs two extra artifacts per binary:
    * a non-stripped twin   (identical flags, only -s removed)
    * the linker map        (-Wl,-Map=...)
  The twin must use the *same* flags as the stripped exe: a twin built without
  --gc-sections cannot be aligned with a --gc-sections binary, and pe_attrib.py
  will (correctly) abort on the resulting gap.

  Usage:
    pwsh -File tools/make-bills.ps1 -Toolchain C:\tools\w64devkit\bin
    set MINIPLAY_FASM_EXE=<path to a 12,288-byte FASM build>   # optional reference bill
#>
param(
    [string]$Toolchain = '',
    [string]$Python = 'python'
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)   # repo root
$out = Join-Path $here 'out'
$bills = Join-Path $here 'docs/bills'
$src = Join-Path $here 'src/MiniPlay.c'
New-Item -ItemType Directory -Force -Path $out, $bills | Out-Null

if ($Toolchain) { $gcc = Join-Path $Toolchain 'gcc.exe' } else { $gcc = (Get-Command gcc).Source }
if (-not (Test-Path -LiteralPath $gcc)) { throw 'gcc not found' }
$attrib = Join-Path $here 'tools/pe_attrib.py'
$libsFull = @('-lwinmm', '-lshell32', '-lcomdlg32', '-luser32', '-lgdi32')
$libsTiny = @('-lwinmm', '-lshell32', '-luser32', '-lgdi32', '-lkernel32')
$stamp = '-Wl,--no-insert-timestamp'

# bills are published, so no absolute path may survive into them
function Hide-LocalPaths([string]$t) {
    $t = $t -replace [regex]::Escape($here), '<repo>'
    if ($env:USERPROFILE) { $t = $t -replace [regex]::Escape($env:USERPROFILE), '<home>' }
    $t = $t -replace '(?i)[A-Z]:\\Users\\[^\\\s]+', '<home>'
    $t = $t -replace '(?i)[A-Z]:\\[^<>"''\s]{0,120}?[\\/]([^\\/"''\s]+\.(exe|map|dll|a|o))', '<path>/$1'
    return $t
}

$jobs = @(
    @{ txt = 'baseline-26112.txt';    exe = 'MiniPlay_baseline.exe'; flags = @();                                                    libs = $libsFull; tag = 'baseline' }
    @{ txt = 'gc-24576.txt';          exe = 'MiniPlay_gc.exe';       flags = @('-Wl,--gc-sections');                                 libs = $libsFull; tag = 'gc' }
    @{ txt = 'freestanding-13312.txt'; exe = 'MiniPlay_13k.exe';      flags = @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections'); libs = $libsTiny; tag = 'freestanding' }
)

foreach ($j in $jobs) {
    $exe = Join-Path $out $j.exe
    if (-not (Test-Path -LiteralPath $exe)) { throw "$($j.exe) missing; run build.ps1 first" }

    $twin = Join-Path $out ("twin_" + $j.tag + ".exe")
    $map = Join-Path $out ("twin_" + $j.tag + ".map")
    & $gcc @('-Os', '-mwindows') @($j.flags) $src '-o' $twin @($j.libs) $stamp "-Wl,-Map=$map"
    if ($LASTEXITCODE -ne 0) { throw "twin build failed: $($j.tag)" }

    $text = (& $Python $attrib 'report' '--exe' $exe '--map' $map '--twin' $twin 2>&1) | Out-String
    if ($LASTEXITCODE -ne 0) { throw "pe_attrib failed for $($exe): $text" }
    $text = Hide-LocalPaths $text
    Set-Content -LiteralPath (Join-Path $bills $j.txt) -Value $text -Encoding utf8
    Write-Host "wrote docs/bills/$($j.txt)"
}

# --- reference bill for a hand-written asm sibling build (12,288 B) --------
$fasm = $env:MINIPLAY_FASM_EXE
if ($fasm -and (Test-Path -LiteralPath $fasm)) {
    $text = (& $Python $attrib 'report' '--exe' $fasm '--all-user' 2>&1) | Out-String
    if ($LASTEXITCODE -eq 0) {
        $text = $text -replace [regex]::Escape($fasm), '<fasm build>'
        Set-Content -LiteralPath (Join-Path $bills 'fasm-12288-reference.txt') -Value (Hide-LocalPaths $text) -Encoding utf8
        Write-Host 'wrote docs/bills/fasm-12288-reference.txt'
    } else { Write-Host "fasm bill failed: $text" }
} else {
    Write-Host 'skip: set MINIPLAY_FASM_EXE to a 12,288-byte FASM build to refresh the reference bill'
}
