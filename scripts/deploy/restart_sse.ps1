# Restart MCP SSE on this machine (adam). Do not use this against Cursor stdio pythonw.
$ErrorActionPreference = "Stop"
$Root = "C:\Tools\1C_mcp"
Get-CimInstance Win32_Process |
    Where-Object { $_.CommandLine -and $_.CommandLine -match "scripts[/\\]run_server\.py" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 2
& powershell -NoProfile -File (Join-Path $Root "scripts\deploy\start_all.ps1")
if ($LASTEXITCODE -ne 0) { throw "start_all.ps1 failed: $LASTEXITCODE" }
git -C $Root rev-parse HEAD
