param(
    [string]$Godot = "",
    [string]$OutputDirectory = ""
)

$repo = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
if (-not $Godot) {
    $Godot = Join-Path $repo '.codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe'
}
if (-not $OutputDirectory) {
    $OutputDirectory = Join-Path $repo 'artifacts/hero_manager'
}
if (-not (Test-Path -LiteralPath $Godot)) {
    throw "Godot executable not found: $Godot"
}
New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$cases = @(
    @{Scene = 'test_hero_manager_chat'; Marker = 'HeroManagerChatTest'; Log = 'godot-chat'},
    @{Scene = 'test_hero_hub_ui'; Marker = 'HeroHubUITest'; Log = 'godot-hub'},
    @{Scene = 'test_arena_chat'; Marker = 'ArenaChatTest'; Log = 'godot-arena'}
)
foreach ($case in $cases) {
    $log = Join-Path $OutputDirectory ($case.Log + '.log')
    $consoleLog = Join-Path $OutputDirectory ($case.Log + '-console.log')
    & $Godot --headless --path (Join-Path $repo 'client') --scene ("res://tests/" + $case.Scene + '.tscn') --log-file $log --quit-after 600 *> $consoleLog
    $code = $LASTEXITCODE
    $output = Get-Content -LiteralPath $consoleLog -Raw
    $complete = '\[' + $case.Marker + '\] checks=\d+ failures=0'
    # Godot can exit zero after a GDScript runtime error or --quit-after timeout.
    if ($code -ne 0 -or $output -match 'SCRIPT ERROR|ObjectDB instances leaked' -or $output -notmatch $complete) {
        throw "$($case.Scene) failed (exit $code). See $consoleLog"
    }
    Write-Output ([regex]::Match($output, $complete).Value)
}
