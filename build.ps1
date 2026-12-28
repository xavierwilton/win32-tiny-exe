#Requires -Version 5.1
<#
  build.ps1 — build three reference binaries from src/MiniPlay.c and print
              their exact byte size and SHA256.

  Targets (all x86_64 Windows GUI, PE32+):
    A. baseline      26,112 B   plain CRT build          (-Os -s -mwindows)
    B. gc-sections   24,576 B   + -Wl,--gc-sections
    C. freestanding  13,312 B   + -nostartfiles -Wl,-e,WinMain  (winning recipe)

  Byte counts only reproduce with the recorded toolchain (see docs/TOOLCHAIN.md).
  A different GCC/binutils build can shift both sizes and hashes.

  Usage:
    pwsh -File build.ps1                       # gcc is taken from PATH
    pwsh -File build.ps1 -Toolchain C:\tools\w64devkit\bin
    pwsh -File build.ps1 -OutDir out -Verbose

  Exit code: 0 = all three sizes+hashes match the recorded values,
             1 = at least one differs (details printed, nothing is rewritten).
#>
param(
    [string]$Toolchain = '',
    [string]$OutDir = 'out'
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$src = Join-Path $here 'src/MiniPlay.c'
if (-not (Test-Path -LiteralPath $src)) { throw "source not found: src/MiniPlay.c" }

if ($Toolchain) {
    $gcc = Join-Path $Toolchain 'gcc.exe'
    if (-not (Test-Path -LiteralPath $gcc)) { throw "gcc.exe not found in -Toolchain '$Toolchain'" }
} else {
    $cmd = Get-Command gcc -ErrorAction SilentlyContinue
    if (-not $cmd) { throw 'gcc not found on PATH; pass -Toolchain <dir with gcc.exe>' }
    $gcc = $cmd.Source
}

$out = Join-Path $here $OutDir
New-Item -ItemType Directory -Force -Path $out | Out-Null

$libsFull = @('-lwinmm', '-lshell32', '-lcomdlg32', '-luser32', '-lgdi32')
$libsTiny = @('-lwinmm', '-lshell32', '-luser32', '-lgdi32', '-lkernel32')
$common = @('-Os', '-s', '-mwindows', '-Wl,--no-insert-timestamp')

# name, output file, extra flags, expected bytes, expected sha256
$targets = @(
    @{ id = 'A'; name = 'baseline';     exe = 'MiniPlay_baseline.exe';     flags = @();                                                                libs = $libsFull; bytes = 26112; sha = '2203A383850CD16DC5798095E117CF490F0315699D9E198F6251044D9AA05EF0' }
    @{ id = 'B'; name = 'gc-sections';  exe = 'MiniPlay_gc.exe';           flags = @('-Wl,--gc-sections');                                              libs = $libsFull; bytes = 24576; sha = 'AC90349DC7DF6EFEE4A730D96B0098AE6C832C4012D463437016452233CA3198' }
    @{ id = 'C'; name = 'freestanding'; exe = 'MiniPlay_13k.exe';          flags = @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections');           libs = $libsTiny; bytes = 13312; sha = '171FF97D6A55A49E508C3D2364BFAC47BDDAE1A9E3852391F4A50C7D4203A773' }
)

function Show-Toolchain {
    param([string]$gccPath)
    Write-Host '--- toolchain ---'
    $v = (& $gccPath -v 2>&1) | Out-String
    foreach ($line in ($v -split "`r?`n")) {
        if ($line -match '^(gcc version|Target|Configured with|Thread model)') { Write-Host "  $line" }
    }
    $ld = Join-Path (Split-Path -Parent $gccPath) 'ld.exe'
    if (Test-Path -LiteralPath $ld) { Write-Host ('  ' + ((& $ld -v 2>&1) | Select-Object -First 1)) }
    Write-Host ('  source SHA256 = ' + (Get-FileHash -LiteralPath $src -Algorithm SHA256).Hash)
    Write-Host ''
}

Show-Toolchain $gcc

$allMatch = $true
foreach ($t in $targets) {
    $exePath = Join-Path $out $t.exe
    if (Test-Path -LiteralPath $exePath) { Remove-Item -LiteralPath $exePath -Force }
    $argv = $common + @($src, '-o', $exePath) + $t.flags + $t.libs
    $log = (& $gcc @argv 2>&1) | Out-String
    if ($LASTEXITCODE -ne 0) {
        Write-Host ("[{0}] {1,-13} BUILD FAILED" -f $t.id, $t.name)
        Write-Host $log
        $allMatch = $false
        continue
    }
    $bytes = (Get-Item -LiteralPath $exePath).Length
    $sha = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash
    $sizeOk = ($bytes -eq $t.bytes)
    $shaOk = ($t.sha -eq '__FILL__') -or ($sha -eq $t.sha)
    if (-not ($sizeOk -and $shaOk)) { $allMatch = $false }
    Write-Host ("[{0}] {1,-13} bytes={2,6}  sha256={3}" -f $t.id, $t.name, $bytes, $sha)
    Write-Host ("               expected {0,6} B  -> {1}   hash -> {2}" -f $t.bytes,
        $(if ($sizeOk) { 'MATCH' } else { 'DIFF by ' + ($bytes - $t.bytes) }),
        $(if ($shaOk) { 'MATCH' } else { 'DIFF' }))
    Write-Host ("               flags: " + ($t.flags -join ' ') + ' ' + ($t.libs -join ' '))
    Write-Host ''
}

if ($allMatch) {
    Write-Host 'RESULT: all three targets match the recorded bytes and hashes.'
    exit 0
} else {
    Write-Host 'RESULT: mismatch. Do NOT overwrite the recorded values; see docs/TOOLCHAIN.md'
    Write-Host '        (toolchain version / alignment / timestamp change both size and hash).'
    exit 1
}
