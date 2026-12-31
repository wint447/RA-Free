$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
$target = Join-Path $root 'AIPet.exe'
$references = @('WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll','System.Xaml.dll','System.Windows.Forms.dll','System.Drawing.dll','System.Web.Extensions.dll')
$flags = foreach ($file in $references) { '/reference:' + (Join-Path $framework $file) }
$meta = Get-Content (Join-Path $root 'pyproject.toml') -Raw -Encoding UTF8
if ($meta -notmatch '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"') { throw "Invalid project version" }
$version = $Matches[1]
$info = Join-Path ([IO.Path]::GetTempPath()) ("AIPet-" + [Guid]::NewGuid() + ".cs")
try {
Set-Content -LiteralPath $info -Encoding UTF8 -Value ('[assembly:System.Reflection.AssemblyVersion("' + $version + '.0")]')
& $compiler /nologo "/win32icon:$root\packaging\AIPet.ico" /target:winexe /optimize+ /codepage:65001 @flags "/resource:$PSScriptRoot\Pet.xaml,Pet.xaml" "/resource:$PSScriptRoot\Bubble.xaml,Bubble.xaml" "/resource:$PSScriptRoot\Settings.xaml,Settings.xaml" "/out:$target" "/resource:$PSScriptRoot\Reader.xaml,Reader.xaml" "$PSScriptRoot\PetReader.cs" "/resource:$PSScriptRoot\Review.xaml,Review.xaml" "$PSScriptRoot\PetActions.cs" "$PSScriptRoot\PetCommands.cs" "$PSScriptRoot\PetReview.cs" "$PSScriptRoot\PetRequest.cs" "$PSScriptRoot\PetPaths.cs" "$PSScriptRoot\PetSetup.cs" "$PSScriptRoot\PetOllama.cs" "$PSScriptRoot\PetStorage.cs" "$PSScriptRoot\PetProjects.cs" "$PSScriptRoot\AIPet.cs" "$PSScriptRoot\Bubble.cs" "$PSScriptRoot\PetEngine.cs" "$PSScriptRoot\PetMarkdown.cs" "$PSScriptRoot\PetActor.cs" "$PSScriptRoot\PetLife.cs" "$PSScriptRoot\PetSettings.cs" "/resource:$PSScriptRoot\Records.xaml,Records.xaml" "$PSScriptRoot\PetRecords.cs" $info
if ($LASTEXITCODE -ne 0) { throw 'AIPet build failed. Close the running pet before rebuilding.' }
} finally { Remove-Item -LiteralPath $info -ErrorAction SilentlyContinue }
Write-Output $target
