# 배포 담당자가 보관하는 RSA 키로 최종 release.json 원문을 서명한다.
param(
    [Parameter(Mandatory=$true)][string]$PrivateKey,
    [string]$ReleaseDir,
    [switch]$CreateKey
)
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Security
$root=(Split-Path -Parent $PSScriptRoot).TrimEnd('\')+'\'
if (!$ReleaseDir) { $ReleaseDir=Join-Path $root 'dist' }
$keyPath=[IO.Path]::GetFullPath($PrivateKey)
if ($keyPath.StartsWith($root,[StringComparison]::OrdinalIgnoreCase)) { throw 'Keep the private key outside the repository.' }
$provider=[Security.Cryptography.CspParameters]::new(24)
$provider.Flags=[Security.Cryptography.CspProviderFlags]::CreateEphemeralKey
$rsa=[Security.Cryptography.RSACryptoServiceProvider]::new(3072,$provider)
$rsa.PersistKeyInCsp=$false
try {
    if ($CreateKey) {
        if ((Test-Path -LiteralPath $keyPath) -or (Test-Path -LiteralPath "$keyPath.public.xml")) { throw 'Key already exists.' }
        $bytes=[Text.Encoding]::UTF8.GetBytes($rsa.ToXmlString($true))
        $sealed=[Security.Cryptography.ProtectedData]::Protect($bytes,$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)
        [IO.File]::WriteAllBytes($keyPath,$sealed)
        [IO.File]::WriteAllText("$keyPath.public.xml",$rsa.ToXmlString($false))
        Write-Output "$keyPath.public.xml"
        return
    }
    $plain=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($keyPath),$null,[Security.Cryptography.DataProtectionScope]::CurrentUser)
    $rsa.FromXmlString([Text.Encoding]::UTF8.GetString($plain))
    $file=Join-Path $ReleaseDir 'release.json'
    $data=[IO.File]::ReadAllBytes($file)
    $meta=[Text.Encoding]::UTF8.GetString($data) | ConvertFrom-Json
    if($meta.product -cne 'AIPet' -or $meta.version -notmatch '^\d+\.\d+\.\d+$'){ throw 'Unexpected release metadata.' }
    $exe=Get-Item -LiteralPath (Join-Path $ReleaseDir "AIPet-Setup-$($meta.version).exe")
    if($exe.Length -ne $meta.size -or (Get-FileHash -LiteralPath $exe.FullName).Hash -ne $meta.sha256 -or $exe.VersionInfo.FileVersion -ne "$($meta.version).0"){throw 'Check the setup file version, size and digest.'}
    [IO.File]::WriteAllBytes("$file.sig",$rsa.SignData($data,'SHA256'))
    Write-Output "$file.sig"
} finally { $rsa.Dispose() }
