# Per-repo fleet start config for mujoco-mcp
# Edit ports/backend target here - start.ps1 is fleet-standard.
@{
    Name         = 'mujoco-mcp'
    BackendPort  = 11046
    FrontendPort = 11047
    HealthPath   = '/health'
    WebRoot      = 'web_sota'
    Backend = @{
        Kind          = 'uvicorn'
        UvicornTarget = 'web_sota.backend.server:app'
        # The engine runs .venv\Scripts\python.exe directly and never syncs on its
        # own, so after a dependency bump the old packages stay and the backend
        # dies on import. Sync on every start.
        SyncExtras    = @('dev')
        SyncOnStart   = $true
        Env           = @{ WEB_PORT = '11046' }
    }
    Frontend = @{
        Kind           = 'vite-bun'
        PackageManager = 'bun'
        InstallOnStart = $true
    }
}
