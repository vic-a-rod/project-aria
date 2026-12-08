$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$modelRoot = Join-Path $projectRoot ".aria\model"
$runtimePath = Join-Path $modelRoot "runtime"
$modelPath = Join-Path $modelRoot "qwen3-4b.gguf"
$download = (Get-Command "curl.exe" -ErrorAction Stop).Source
$architecture = [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture.ToString()

switch ($architecture) {
    "X64" {
        $asset = "llama-b13056-bin-win-cpu-x64.zip"
        $runtimeHash = "9cbd45d376128061f586b3c84b964ea85161a956607d4d6297f94b2780451a09"
    }
    "Arm64" {
        $asset = "llama-b13056-bin-win-cpu-arm64.zip"
        $runtimeHash = "2f902135a4fedd2ab7b5128bccd26d49605feedebba17f1f385ce8b3fae44913"
    }
    default { throw "Aria AI setup requires 64-bit Windows on x64 or ARM64." }
}

function Get-VerifiedFile {
    param([string]$Uri, [string]$Path, [string]$Hash)

    if ((Test-Path -LiteralPath $Path -PathType Leaf) -and
        ((Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash -eq $Hash)) {
        return
    }
    $temporaryPath = "$Path.download"
    & $download --fail --location --retry 2 --output $temporaryPath $Uri
    if ($LASTEXITCODE -ne 0) {
        throw "Download failed. Run setup again to retry."
    }
    if ((Get-FileHash -LiteralPath $temporaryPath -Algorithm SHA256).Hash -ne $Hash) {
        throw "Download integrity check failed for $Path."
    }
    Move-Item -LiteralPath $temporaryPath -Destination $Path -Force
}

New-Item -ItemType Directory -Path $modelRoot -Force | Out-Null
$archive = Join-Path $modelRoot $asset
Get-VerifiedFile "https://github.com/ggml-org/llama.cpp/releases/download/b13056/$asset" $archive $runtimeHash
Expand-Archive -LiteralPath $archive -DestinationPath $runtimePath -Force
$server = Get-ChildItem -LiteralPath $runtimePath -Filter "llama-server.exe" -Recurse -File |
    Select-Object -First 1
if (-not $server) {
    throw "The llama.cpp archive did not contain llama-server.exe."
}

$modelUrl = "https://huggingface.co/bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF/resolve/main/Qwen_Qwen3-4B-Instruct-2507-Q4_K_M.gguf"
Get-VerifiedFile $modelUrl $modelPath "2fde00ce69dd4899c70d020845e2638353015bba0fdf161b3eb965f2bca4464e"
Write-Host "Aria AI is installed. Run Stop Aria.cmd, then Start Aria.cmd to enable it."
Read-Host "Press Enter to close" | Out-Null
