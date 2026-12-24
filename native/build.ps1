$ErrorActionPreference = "Stop"

# Windows PowerShell 5.1 with Stop ends the script at a native command's first redirected
# stderr line, whatever its exit code (BUG-107).
function Invoke-Quiet {
    param([scriptblock]$Command)
    $ErrorActionPreference = 'Continue'
    & $Command *> $null
}

$Root = Split-Path -Parent $PSScriptRoot
$RepoName = Split-Path -Leaf $Root
$Triple = "x86_64-pc-windows-msvc"
$ResourceDir = "$PSScriptRoot\resources"
$DevDir = "$PSScriptRoot\binaries"
New-Item -ItemType Directory -Force -Path $ResourceDir, $DevDir | Out-Null

Write-Host "=== ${RepoName} Tauri Release Build ===" -ForegroundColor Cyan

# Step 1: TypeScript lint gate + frontend build
$frontendDirs = @("web_sota", "webapp/frontend", "webapp")
foreach ($dir in $frontendDirs) {
    $frontend = Join-Path $Root $dir
    if (Test-Path "$frontend\package.json") {
        Write-Host "-> [1/4] Building frontend ($dir)..." -ForegroundColor Yellow
        Push-Location $frontend
        Invoke-Quiet { & "$env:USERPROFILE\.bun\bin\bun.exe" install --frozen-lockfile }
        if ($LASTEXITCODE -ne 0) { throw "bun install failed with exit code $LASTEXITCODE" }

        Write-Host "  tsc --noEmit..." -ForegroundColor Gray
        $tscOut = & { $ErrorActionPreference = 'Continue'; npx tsc --noEmit 2>&1 } | Out-String
        $tscExit = $LASTEXITCODE
        if ($tscExit -ne 0) {
            Write-Host "  TypeScript compilation FAILED - fix errors before building NSIS" -ForegroundColor Red
            Write-Host $tscOut
            throw "TypeScript compilation failed - fix all errors before building NSIS installer"
        }

        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }
        Pop-Location
        break
    }
}

# Step 2: PyInstaller backend (onefile)
Write-Host "-> [2/4] PyInstaller backend..." -ForegroundColor Yellow

# Gate: verify entry point exists before PyInstaller (catches silent 0-byte exe)
$entryFile = "$Root\run_server.py"
if (-not (Test-Path $entryFile)) {
    throw "run_server.py not found at $entryFile - the spec file references this as the entry point. Create run_server.py with dual-transport (MCP_PORT → HTTP, fallback → stdio) before building."
}

$specFile = "$Root\${RepoName}-backend.spec"
if (-not (Test-Path $specFile)) {
    throw "Backend spec file not found at $specFile - create ${RepoName}-backend.spec before building NSIS installer."
}

Push-Location $Root

# Patch fastmcp to not crash on missing metadata (dist-info stripped below)
$fm = "$Root\.venv\Lib\site-packages\fastmcp\__init__.py"
if (Test-Path $fm) {
    $c = Get-Content $fm -Raw
    if ($c -match 'except PackageNotFoundError:\s+    __version__ = _version\("fastmcp"\)') {
        $c = $c -replace 'except PackageNotFoundError:\s+    __version__ = _version\("fastmcp"\)', 'except PackageNotFoundError:
    try:
        __version__ = _version("fastmcp")
    except PackageNotFoundError:
        __version__ = "0.0.0"'
        Set-Content $fm -Value $c -Encoding utf8
        Write-Host "  Patched fastmcp metadata fallback" -ForegroundColor Yellow
    }
}

# Use project venv pyinstaller, not global
$pyiExe = "$Root\.venv\Scripts\pyinstaller.exe"
if (-not (Test-Path $pyiExe)) {
    Write-Host "  Installing pyinstaller in project venv..." -ForegroundColor Yellow
    uv add --dev pyinstaller
}

# Pre-clean stale exe to avoid PermissionError on rebuild
Remove-Item "$Root\dist\${RepoName}-backend.exe" -Force -ErrorAction SilentlyContinue

& $pyiExe "$specFile" --clean --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed with exit code $LASTEXITCODE" }

# Gate: smoke-test the frozen binary (catches import crashes generically)
$frozenExe = "$Root\dist\${RepoName}-backend.exe"
Write-Host "  Smoke-testing frozen binary..." -ForegroundColor Yellow
# A port the system picks: a fixed one may be another program's.
$probe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$probe.Start(); $testPort = $probe.LocalEndpoint.Port; $probe.Stop()
$oldPort = $env:MUJOCO_MCP_PORT; $oldHost = $env:MUJOCO_MCP_HOST
$env:MUJOCO_MCP_PORT = "$testPort"; $env:MUJOCO_MCP_HOST = "127.0.0.1"
$testProc = Start-Process -FilePath $frozenExe -NoNewWindow -PassThru -RedirectStandardError "$Root\dist\pyi-crash.log"
$env:MUJOCO_MCP_PORT = $oldPort; $env:MUJOCO_MCP_HOST = $oldHost
$health = $null
for ($i = 0; $i -lt 60 -and -not $health -and -not $testProc.HasExited; $i++) {
    try { $health = Invoke-RestMethod "http://127.0.0.1:$testPort/api/health" -TimeoutSec 3 } catch { Start-Sleep -Seconds 1 }
}
# The whole tree: killing only the launcher leaves the real process holding the exe and the port.
Invoke-Quiet { taskkill.exe /F /T /PID $testProc.Id }
if (-not $health -or -not $health.mujoco_available) {
    $crash = Get-Content "$Root\dist\pyi-crash.log" -Raw
    throw "Frozen binary did not answer /api/health with MuJoCo available:`n$crash"
}
Remove-Item "$Root\dist\pyi-crash.log" -Force -ErrorAction SilentlyContinue
Write-Host "  Frozen binary smoke test PASSED" -ForegroundColor Green

# Gate: without a port the same exe is a stdio MCP server; stdout must carry JSON-RPC only
$oldMcpPort = $env:MCP_PORT
Remove-Item env:MUJOCO_MCP_PORT, env:MCP_PORT -ErrorAction SilentlyContinue
& "$Root\.venv\Scripts\python.exe" "$Root\scripts\smoke_stdio.py" $frozenExe
$stdioExit = $LASTEXITCODE
$env:MUJOCO_MCP_PORT = $oldPort; $env:MCP_PORT = $oldMcpPort
if ($stdioExit -ne 0) { throw "Frozen binary failed the stdio MCP handshake" }

Pop-Location

# Step 3: Embed in Tauri resources (+ dev fallback) with size gate
Write-Host "-> [3/4] Embedding backend..." -ForegroundColor Yellow
$src = "$Root\dist\${RepoName}-backend.exe"
if (-not (Test-Path $src)) { throw "Backend exe not found at $src - PyInstaller step failed" }

# Size gate: a real onefile PyInstaller binary is >= 5 MB
$sizeMB = (Get-Item $src).Length / 1MB
if ($sizeMB -lt 5) {
    throw "Backend exe is only $([math]::Round($sizeMB, 1)) MB at $src - PyInstaller produced an empty/broken binary. Check $Root\build\${RepoName}-backend\warn-*.txt for hidden import warnings."
}
Copy-Item $src "$ResourceDir\${RepoName}-backend.exe" -Force
Copy-Item $src "$DevDir\${RepoName}-backend-$Triple.exe" -Force
Write-Host "  Backend exe: $([math]::Round($sizeMB, 1)) MB" -ForegroundColor Green

# Bundle .env.example (NOT .env - dev .env has personal API keys)
$envExample = "$Root\.env.example"
if (Test-Path $envExample) {
    Copy-Item $envExample "$ResourceDir\.env.example" -Force
    Write-Host "  Bundled .env.example OK" -ForegroundColor Green
} else {
    Write-Host "  WARNING: .env.example not found at repo root" -ForegroundColor DarkYellow
}

# Step 4: Single NSIS installer
Write-Host "-> [4/4] Tauri NSIS bundle..." -ForegroundColor Yellow
Push-Location $PSScriptRoot
$env:Path = "$env:USERPROFILE\.cargo\bin;$env:Path"
npx @tauri-apps/cli build --bundles nsis
if ($LASTEXITCODE -ne 0) { throw "Tauri build failed with exit code $LASTEXITCODE" }
Pop-Location

# Stage to repo dist/
$distDir = Join-Path $Root "dist"
New-Item -ItemType Directory -Force -Path $distDir | Out-Null
$nsisDir = "$PSScriptRoot\target\release\bundle\nsis"
if (Test-Path $nsisDir) { Copy-Item "$nsisDir\*-setup.exe" "$distDir\" -Force }
$strayExe = "$PSScriptRoot\target\release\mujoco-mcp-backend.exe"
if (Test-Path $strayExe) { Remove-Item $strayExe -Force; Write-Host "  Cleaned stray: $strayExe" -ForegroundColor DarkGray }

Write-Host "=== Build complete ===" -ForegroundColor Green
Write-Host "Ship: $nsisDir\*.exe"
