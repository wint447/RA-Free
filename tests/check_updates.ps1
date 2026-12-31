# 로컬 파일과 임시 키만 사용한다. 실제 설치 파일을 실행하지 않는다.
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$app=[Reflection.Assembly]::LoadFrom((Join-Path $root 'AIPet.exe'))
$type=$app.GetType('PetUpdate')
$find=$type.GetMethod('Find')
$parse=$type.GetMethod('Parse')
$get=$type.GetMethod('Download')
$dir=Join-Path $env:TEMP ('aipet-update-'+[guid]::NewGuid())
$dest=Join-Path $dir 'out'
New-Item -ItemType Directory -Path $dir | Out-Null
$provider=[Security.Cryptography.CspParameters]::new(24)
$provider.Flags=[Security.Cryptography.CspProviderFlags]::CreateEphemeralKey
$rsa=[Security.Cryptography.RSACryptoServiceProvider]::new(2048,$provider)
function Assert-UpdateRejected([scriptblock]$work) {
    try { & $work } catch {
        if($_.Exception.GetBaseException() -is [IO.InvalidDataException] -or
           $_.Exception.GetBaseException() -is [OperationCanceledException]) {return}
        throw
    }
    throw 'Invalid release was accepted'
}
try {
    $exe=Join-Path $dir 'AIPet-Setup-100.0.0.exe'
    $stub=Join-Path $dir 'stub.cs'
    Set-Content -Encoding ASCII -LiteralPath $stub -Value '[assembly:System.Reflection.AssemblyVersion("100.0.0.0")] class Stub {static void Main(){}}'
    & (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe') /nologo /target:winexe "/out:$exe" $stub
    if($LASTEXITCODE){throw 'stub compile'}
    $meta=@{product='AIPet'; version='100.0.0'; size=(Get-Item $exe).Length; notes='Test'; sha256=(Get-FileHash $exe).Hash}
    $json=[Text.Encoding]::UTF8.GetBytes(($meta|ConvertTo-Json))
    [IO.File]::WriteAllBytes((Join-Path $dir 'release.json'),$json)
    $key=$rsa.ToXmlString($false)
    $sig=$rsa.SignData($json,'SHA256')
    $r=$parse.Invoke($null,@($json,$key,$sig))
    if($r.version -ne '100.0.0'){throw 'signed release'}
    $sig[0]=$sig[0] -bxor 1
    Assert-UpdateRejected { $parse.Invoke($null,@($json,$key,$sig)) }
    $dir=$dir.psobject.BaseObject
    $dest=$dest.psobject.BaseObject
    $release=$find.Invoke($null,@($dir))
    $token=[Threading.CancellationToken]::None
    $file=$get.Invoke($null,@($release,$dir,$dest,$token,$null))
    if((Get-FileHash $file).Hash -ne $meta.sha256){throw 'download hash'}
    Assert-UpdateRejected { $get.Invoke($null,@($release,$dir,$dest,[Threading.CancellationToken]::new($true),$null)) }
    $release.size--
    Assert-UpdateRejected { $get.Invoke($null,@($release,$dir,$dest,$token,$null)) }
    $release.size++
    $release.sha256='0'*64
    Assert-UpdateRejected { $get.Invoke($null,@($release,$dir,$dest,$token,$null)) }
    if((Get-FileHash $file).Hash -ne $meta.sha256 -or @(Get-ChildItem $dest).Count -ne 1){throw 'download was replaced'}
    foreach($v in @('0.0.1',$app.GetName().Version.ToString(3))){
        $meta.version=$v
        $old=[Text.Encoding]::UTF8.GetBytes(($meta|ConvertTo-Json))
        if($null -ne $parse.Invoke($null,@($old,$null,$null))){throw 'downgrade'}
    }
    $meta.version='../100.1.0'
    Assert-UpdateRejected { $parse.Invoke($null,@([Text.Encoding]::UTF8.GetBytes(($meta|ConvertTo-Json)),$null,$null)) }
    'signed release, local download, cancellation, tamper, version checks OK'
    $feed=New-Item -ItemType Directory -Path (Join-Path $dir 'feed')
    Copy-Item -LiteralPath (Join-Path $dir 'release.json') -Destination $feed.FullName
    Copy-Item -LiteralPath (Join-Path $root 'AIPet.exe') -Destination $dir
    Set-Content -LiteralPath (Join-Path $dir 'AIPet.mode') -Value 'installed' -Encoding ASCII
    $test=Join-Path $dir 'UpdateFlow.exe'
    & (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe') /nologo "/out:$test" (Join-Path $PSScriptRoot 'UpdateFlow.cs')
    if($LASTEXITCODE){throw 'flow compile'}
    $env:AIPET_DATA_DIR=$dir
    & $test
    if($LASTEXITCODE){throw 'auto check'}
} finally {
    $rsa.Dispose()
    $path=(Resolve-Path -LiteralPath $dir).Path
    if($path -eq $dir -and (Split-Path -Parent $path) -eq (Resolve-Path $env:TEMP).Path -and (Split-Path -Leaf $path) -match '^aipet-update-[a-f0-9-]{36}$'){
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
