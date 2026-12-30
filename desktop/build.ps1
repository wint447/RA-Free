$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$compiler = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
& $compiler /nologo /target:winexe /optimize+ /codepage:65001 /reference:System.Windows.Forms.dll /reference:System.Drawing.dll /reference:System.Web.Extensions.dll "/out:$root\RA-Free.exe" "$PSScriptRoot\Chat.cs" "$PSScriptRoot\ProjectManager.cs" "$PSScriptRoot\ExternalConfirm.cs" "$PSScriptRoot\EditConfirm.cs"
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
