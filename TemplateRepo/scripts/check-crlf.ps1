$ErrorActionPreference = 'Stop'

$output = git -c core.quotePath=false ls-files -z -- '*.cs'
if ($LASTEXITCODE -ne 0) {
    throw 'Could not list tracked C# files.'
}

$files = @((($output -join "`n") -split "`0") | Where-Object { $_ -ne '' })
$invalidFiles = @()
foreach ($file in $files) {
    $path = Join-Path $PWD $file
    $text = [System.IO.File]::ReadAllText($path)
    if ($text -match '(?<!\r)\n|\r(?!\n)') {
        $invalidFiles += $file
    }
}

if ($invalidFiles.Count -gt 0) {
    Write-Error ("C# files must use CRLF: " + ($invalidFiles -join ', '))
    exit 1
}

Write-Host 'All tracked C# files use CRLF.'
