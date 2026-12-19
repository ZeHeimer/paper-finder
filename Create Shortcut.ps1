# Puts a "Paper Finder" shortcut (with the icon) on your Desktop.
# Right-click this file > Run with PowerShell.  Optional: -Out "C:\path\Name.lnk"
param([string]$Out = (Join-Path ([Environment]::GetFolderPath('Desktop')) 'Paper Finder.lnk'))
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($Out)
$s.TargetPath = Join-Path $here 'Paper Finder.bat'
$s.WorkingDirectory = $here
$s.IconLocation = Join-Path $here 'icon.ico'
$s.Save()
Write-Host "Shortcut created: $Out"
