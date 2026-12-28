#Requires -Version 5.1
<#
  build-negatives.ps1 — reproduce every negative result recorded in README.

  Each arm is built from src/MiniPlay.c with the recorded toolchain; the script
  prints bytes (or the first link error) and, for the sub-512 alignment arms,
  whether the loader accepts the image.

  Usage:
    pwsh -File tools/build-negatives.ps1 -Toolchain C:\tools\w64devkit\bin
    pwsh -File tools/build-negatives.ps1 -Toolchain <...> -UcrtToolchain <WinLibs UCRT bin>
#>
param(
    [string]$Toolchain = '',
    [string]$UcrtToolchain = ''
)

$ErrorActionPreference = 'Continue'
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$out = Join-Path $here 'out/negatives'
$src = Join-Path $here 'src/MiniPlay.c'
New-Item -ItemType Directory -Force -Path $out | Out-Null

function Resolve-Gcc([string]$dir) {
    if ($dir) { return (Join-Path $dir 'gcc.exe') }
    return (Get-Command gcc).Source
}
$gcc = Resolve-Gcc $Toolchain
if (-not (Test-Path -LiteralPath $gcc)) { throw 'recorded gcc not found' }

$stamp = '-Wl,--no-insert-timestamp'
$libsFull = @('-lwinmm', '-lshell32', '-lcomdlg32', '-luser32', '-lgdi32')
$libsTiny = @('-lwinmm', '-lshell32', '-luser32', '-lgdi32', '-lkernel32')

function Invoke-Arm {
    param([string]$id, [string]$note, [string[]]$flags, [string[]]$libs, [string]$gccPath, [switch]$TryRun)
    $exe = Join-Path $out ($id + '.exe')
    if (Test-Path -LiteralPath $exe) { Remove-Item -LiteralPath $exe -Force }
    $argv = @('-Os', '-s', '-mwindows') + $flags + @($src, '-o', $exe) + $libs + @($stamp)
    if ($id -eq 'N2') { $argv = @('-O2', '-s', '-mwindows') + $flags + @($src, '-o', $exe) + $libs + @($stamp) }
    $log = (& $gccPath @argv 2>&1) | Out-String
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $first = ($log -split "`r?`n" | Where-Object { $_ -match 'undefined reference|error|cannot' } | Select-Object -First 1)
        Write-Host ("{0,-3} BUILD FAILED  {1}" -f $id, $note)
        Write-Host ("     first error: {0}" -f ($first -replace '^.*ld\.exe:\s*', ''))
    } else {
        $bytes = (Get-Item -LiteralPath $exe).Length
        $line = "{0,-3} bytes={1,6}   {2}" -f $id, $bytes, $note
        if ($TryRun) {
            try {
                $p = Start-Process -FilePath $exe -WorkingDirectory $out -PassThru -ErrorAction Stop
                Start-Sleep -Seconds 2
                $alive = -not $p.HasExited
                if (-not $p.HasExited) { try { $p.Kill() } catch {} }
                $line += "   [launch ok, alive 2s=$alive]"
            } catch {
                $line += '   [LOADER REJECTED: not a valid application for this OS platform]'
            }
        }
        Write-Host $line
    }
    Write-Host ''
}

Write-Host "gcc = $gcc"
Write-Host ''

Invoke-Arm 'N1' '-ffunction-sections -fdata-sections + --gc-sections' @('-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections') $libsFull $gcc
Invoke-Arm 'N2' '-O2 instead of -Os' @() $libsFull $gcc
Invoke-Arm 'N3' '--file-alignment,4096 --section-alignment,4096' @('-Wl,--gc-sections', '-Wl,--file-alignment,4096', '-Wl,--section-alignment,4096') $libsFull $gcc
Invoke-Arm 'N4' 'freestanding + --disable-reloc-section' @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections', '-Wl,--disable-reloc-section') $libsTiny $gcc
Invoke-Arm 'N5' 'freestanding + --disable-dynamicbase' @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections', '-Wl,--disable-dynamicbase') $libsTiny $gcc
Invoke-Arm 'N6' 'freestanding + --no-seh' @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections', '-Wl,--no-seh') $libsTiny $gcc
Invoke-Arm 'N7' 'freestanding + --file-alignment,256' @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections', '-Wl,--file-alignment,256') $libsTiny $gcc -TryRun
Invoke-Arm 'N8' 'freestanding + --file-alignment,128' @('-nostartfiles', '-Wl,-e,WinMain', '-Wl,--gc-sections', '-Wl,--file-alignment,128') $libsTiny $gcc -TryRun
Invoke-Arm 'N9' 'no CRT: -nostdlib, no msvcrt' @('-nostdlib', '-Wl,-e,WinMain', '-Wl,--gc-sections') $libsTiny $gcc

if ($UcrtToolchain) {
    $gccU = Join-Path $UcrtToolchain 'gcc.exe'
    if (Test-Path -LiteralPath $gccU) {
        Write-Host "UCRT toolchain gcc = $gccU"
        Invoke-Arm 'N10' 'UCRT toolchain, plain CRT build' @() $libsFull $gccU
        Invoke-Arm 'N11' 'UCRT toolchain + --gc-sections' @('-Wl,--gc-sections') $libsFull $gccU
    }
} else {
    Write-Host 'skip N10/N11: pass -UcrtToolchain <dir with gcc.exe> to measure the UCRT arm'
}
