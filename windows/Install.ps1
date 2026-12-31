# SDR Scanner on Windows: the same scanner app as on the Mac mini, plus SDRTrunk and a dongle test, in one go.
# (31 Dec 2026) Run it again any time: it updates the app from GitHub and keeps your lists.
param([int]$SecondsPerRun = 60, [switch]$TestOnly, [switch]$NoTest)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
$Here  = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Root  = Join-Path $env:USERPROFILE 'SDRScanner-runtime'
$Dash  = Join-Path $env:USERPROFILE 'SDRScanner'
$Rtl   = Join-Path $Root 'rtl-sdr'
$Log   = Join-Path $Here 'dongle-test-result.txt'
New-Item -ItemType Directory -Force -Path $Root | Out-Null
Set-Content -Path $Log -Value ("Dongle test on " + $env:COMPUTERNAME + ", " + (Get-Date))

function Say($text, $color = 'White') { Write-Host $text -ForegroundColor $color; Add-Content -Path $Log -Value $text }
function Get-File($url, $dest, $sha256) {
    if ((Test-Path $dest) -and $sha256 -and ((Get-FileHash $dest -Algorithm SHA256).Hash -eq $sha256)) { return }
    Write-Host "Downloading $url"
    Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
    if ($sha256 -and ((Get-FileHash $dest -Algorithm SHA256).Hash -ne $sha256)) { Remove-Item $dest; throw "The download of $url is not the expected file. Nothing was installed from it." }
}
function Stop-Scanner {   # only the scanner's own programs
    Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
        ($_.CommandLine -like "*$Dash*" -and $_.Name -like 'python*') -or ($_.ExecutablePath -like "$Root\*") -or ($_.Name -eq 'java.exe' -and $_.CommandLine -like '*sdr-trunk*')
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
}
function Get-Dongle { @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.InstanceId -match '^USB\\VID_0BDA&PID_283[28]' }) }
function Get-RadioPart {   # the part of the stick the radio uses: interface 0, or the whole stick when it is not split up
    $d = @(Get-Dongle)
    $i = @($d | Where-Object { $_.InstanceId -match 'MI_00' })
    if ($i.Count) { $i[0] } elseif ($d.Count) { $d[0] } else { $null }
}
function Test-Driver {
    $p = Get-RadioPart
    if (-not $p) { return $false }
    $s = (Get-PnpDeviceProperty -InstanceId $p.InstanceId -KeyName 'DEVPKEY_Device_Service' -ErrorAction SilentlyContinue).Data
    return ($s -match '^WinUSB$')
}

if (-not [Environment]::Is64BitOperatingSystem) { throw 'This needs 64-bit Windows.' }
if (-not (Test-Path (Join-Path $Here 'files\mine.zip'))) { Write-Host 'Please unzip the download first (right-click > Extract All), then run START HERE from the unzipped folder.' -ForegroundColor Yellow; exit 1 }
Stop-Scanner

# ---------------------------------------------------------------- tools
$zip = Join-Path $Root 'rtl-sdr-1.3.6.zip'
Get-File 'https://github.com/rtlsdrblog/rtl-sdr-blog/releases/download/v1.3.6/Release.zip' $zip 'a331691535fc99cfe21bc83b825c7b03f9f71022f93bc3f85254eb1d49fa77ab'
if (-not (Test-Path (Join-Path $Rtl 'x64\rtl_sdr.exe'))) { Expand-Archive -Path $zip -DestinationPath $Rtl -Force }
$RtlSdr = Join-Path $Rtl 'x64\rtl_sdr.exe'

# ---------------------------------------------------------------- is it there, and does it have the right driver?
Say ''
Say 'STEP 1 of 3 - Does Windows see the dongle?' 'Cyan'
while (-not @(Get-Dongle).Count) {
    Say 'Windows does not see the dongle.' 'Yellow'
    $a = Read-Host 'Plug it straight into the PC (no hub, no extension). Press Enter to look again, or type Q to give up'
    if ($a -match '^[qQ]') { Say 'RESULT: Windows never saw the dongle. If you tried two ports, the dongle is dead.' 'Red'; exit 1 }
    Start-Sleep -Seconds 2
}
Say 'Yes, Windows sees it.' 'Green'

$tries = 0
while (-not (Test-Driver)) {
    if ($tries -eq 0) {
        Say 'It needs the radio driver (one time only). Opening Zadig...' 'Yellow'
        $zadig = Join-Path $Root 'zadig-2.9.exe'
        Get-File 'https://github.com/pbatard/libwdi/releases/download/v1.5.1/zadig-2.9.exe' $zadig '4ecaa95df3da3621486a043aef8b3050b8bafe7c901402871e816229ef82039b'
    }
    Write-Host ''
    Write-Host '  In the Zadig window:' -ForegroundColor Cyan
    Write-Host '   1. Options menu > tick "List All Devices"'
    Write-Host '   2. In the drop-down, choose "Bulk-In, Interface (Interface 0)" or "NESDR SMArt v5"'
    Write-Host '      Check that USB ID says 0BDA 2838. If it says anything else, STOP: that is another device.' -ForegroundColor Yellow
    Write-Host '   3. The box right of the green arrow must say WinUSB'
    Write-Host '   4. Click "Replace Driver" or "Install Driver", wait for it to finish, close Zadig'
    Write-Host ''
    try { Start-Process -FilePath (Join-Path $Root 'zadig-2.9.exe') } catch { Say 'Zadig did not open (Windows asked for permission and it was declined).' 'Yellow' }
    $a = Read-Host 'Press Enter when Zadig is done, or type Q to stop'
    if ($a -match '^[qQ]') { Say 'STOPPED: the driver was not installed, so the dongle was not tested.' 'Yellow'; exit 2 }
    Start-Sleep -Seconds 3; $tries++
    if (-not (Test-Driver)) { Say 'The driver is not in place yet. Unplug the dongle, plug it back in, and try once more.' 'Yellow' }
}
Say 'Radio driver is in place.' 'Green'

function Test-DongleSpeed {
    # full speed, five times, a fresh start each time
    Say ''
    Say "Dongle test - running it at full speed: 5 runs of $SecondsPerRun seconds. Leave it alone until it is done." 'Cyan'
    $rate = 2400000; $good = 0; $gone = 0; $run = 0
    foreach ($mhz in 128.8, 132.8, 444.8, 160.95, 128.8) {
        $run++
        $err = Join-Path $Root 'run.err.txt'; $out = Join-Path $Root 'run.out.txt'
        $hz = [int64]($mhz * 1000000); $n = [int64]$rate * $SecondsPerRun
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $p = Start-Process -FilePath $RtlSdr -ArgumentList "-f $hz -s $rate -g 40.2 -n $n NUL" -PassThru -WindowStyle Hidden -RedirectStandardError $err -RedirectStandardOutput $out
        $null = $p.Handle
        $lost = $false
        while (-not $p.HasExited -and $clock.Elapsed.TotalSeconds -lt ($SecondsPerRun + 20)) {
            Start-Sleep -Milliseconds 1500
            if (-not @(Get-Dongle).Count) { $lost = $true; break }
        }
        $took = $clock.Elapsed.TotalSeconds
        $hung = -not $p.HasExited
        if ($hung) { try { $p.Kill() } catch { }; $p.WaitForExit(5000) | Out-Null }
        $text = ''; if (Test-Path $err) { $text = [string](Get-Content $err -Raw) }
        $bad = ''
        if ($lost)                                        { $bad = 'the dongle DISAPPEARED from USB'; $gone++ }
        elseif ($text -match 'No supported devices')      { $bad = 'the dongle was not found when it was started'; $gone++ }
        elseif ($hung)                                    { $bad = 'the dongle STALLED: it stopped sending data' }
        elseif ($text -match 'usb_(open|claim)_interface|usb_open error|Failed to open') { $bad = 'the dongle could not be opened (another radio program running, or the driver)' }
        elseif ($text -match 'Failed to submit|No supported tuner|library error|WARNING: Failed' -or [regex]::Matches($text, 'failed with -\d').Count -ge 3) { $bad = 'the dongle gave USB errors' }
        elseif ($p.ExitCode -ne 0 -and $text -notmatch 'User cancel')                        { $bad = 'the test program ended with an error (code ' + $p.ExitCode + ')' }
        elseif ($took -lt $SecondsPerRun * 0.9)           { $bad = 'the data ended early, after ' + [int]$took + ' s' }
        elseif ($took -gt $SecondsPerRun * 1.05 + 6)      { $bad = 'data was being LOST: ' + $SecondsPerRun + ' s of signal took ' + [int]$took + ' s' }
        if ($bad) { Say ("  Run {0}, {1} MHz: FAILED - {2}" -f $run, $mhz, $bad) 'Red'; Add-Content $Log $text } else { $good++; Say ("  Run {0}, {1} MHz: OK ({2} s without a break)" -f $run, $mhz, [int]$took) 'Green' }
        Start-Sleep -Seconds 3
    }

    Say ''
    if ($good -eq 5) {
        Say 'RESULT: PASS - the dongle held full speed in all 5 runs. It works on this PC.' 'Green'
        Say 'That points to the Dell dock (or its cable), not the dongle.' 'Green'
    } elseif ($good -eq 0) {
        Say 'RESULT: FAIL - the dongle did not finish a single run, away from the Dell dock.' 'Red'
        Say 'Try one more USB port on the PC. If it fails there too, replace the dongle.' 'Red'
    } else {
        Say "RESULT: UNRELIABLE - $good of 5 runs were good, on a PC without the Dell dock." 'Yellow'
        Say 'Run this once more in another USB port. If it still drops, the dongle is failing.' 'Yellow'
    }
    Say "Saved in: $Log"
}
if ($TestOnly) { Test-DongleSpeed; exit 0 }

Say ''
Say 'STEP 2 of 3 - Installing the scanner (about 200 MB the first time, a few minutes)' 'Cyan'
# ---------------------------------------------------------------- the scanner app, from its own GitHub page
$src = Join-Path $Root 'app.zip'; $tmp = Join-Path $Root 'app-unpack'
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
Remove-Item $src -Force -ErrorAction SilentlyContinue
Get-File 'https://github.com/mattdavidholmes-sketch/sdrscanner/archive/refs/heads/main.zip' $src $null
Expand-Archive -Path $src -DestinationPath $tmp -Force
$inner = Get-ChildItem $tmp -Directory | Select-Object -First 1
if (-not (Test-Path (Join-Path $inner.FullName 'windows\run.py'))) { throw 'The app download is incomplete. Run START HERE again.' }
New-Item -ItemType Directory -Force -Path $Dash | Out-Null
Copy-Item (Join-Path $inner.FullName '*') $Dash -Recurse -Force
Remove-Item $tmp, $src -Recurse -Force -ErrorAction SilentlyContinue
# your own lists (channels, history, CHIRP): only what is not there yet, so running this again never overwrites anything
$mine = Join-Path $Root 'mine-unpack'
if (Test-Path $mine) { Remove-Item $mine -Recurse -Force }
Expand-Archive -Path (Join-Path $Here 'files\mine.zip') -DestinationPath $mine -Force
Get-ChildItem $mine -Recurse -File | ForEach-Object {
    $to = Join-Path $Dash $_.FullName.Substring($mine.Length + 1)
    if (-not (Test-Path $to)) { New-Item -ItemType Directory -Force -Path (Split-Path -Parent $to) | Out-Null; Copy-Item $_.FullName $to }
}
Remove-Item $mine -Recurse -Force
# radio tools and the audio filter
$bin = Join-Path $Root 'bin'; New-Item -ItemType Directory -Force -Path $bin | Out-Null
Copy-Item (Join-Path $Rtl 'x64\*') $bin -Force
Expand-Archive -Path (Join-Path $Here 'files\sox.zip') -DestinationPath $bin -Force
# Python, in its own folder: nothing else on this PC is touched
$py = Join-Path $Root 'python\python.exe'
if (-not (Test-Path $py)) {
    $tgz = Join-Path $Root 'python.tar.gz'
    Get-File 'https://github.com/astral-sh/python-build-standalone/releases/download/20241016/cpython-3.12.7%2B20241016-x86_64-pc-windows-msvc-install_only_stripped.tar.gz' $tgz 'fa8ac308a7cd1774d599ad9a29f1e374fbdc11453b12a8c50cc4afdb5c4bfd1a'
    & "$env:SystemRoot\System32\tar.exe" -xzf $tgz -C $Root
    if (-not (Test-Path $py)) { throw 'Python did not unpack.' }
    Remove-Item $tgz -Force
}
$ErrorActionPreference = 'Continue'
& $py -m pip install --quiet --disable-pip-version-check --no-warn-script-location --only-binary=:all: numpy==2.5.4 scipy==1.18.1 psutil==7.2.2 sounddevice==0.5.6 certifi 2>&1 | ForEach-Object { "$_" } | Out-Host
$check = (& $py -c "import numpy, scipy.signal, psutil, sounddevice, certifi; print('ready')" 2>&1 | ForEach-Object { "$_" }) -join "`n"
$ErrorActionPreference = 'Stop'
if ($check -notmatch 'ready') { Say $check 'Red'; throw 'The Python parts did not install. Check the internet connection and run START HERE again.' }
Say 'Scanner installed.' 'Green'

# ---------------------------------------------------------------- SDRTrunk
$App  = Join-Path $env:USERPROFILE 'Applications\sdr-trunk-nightly'
$tz   = Join-Path $Root 'sdr-trunk.zip'
$tmp  = Join-Path $Root 'sdr-trunk-unpack'
if (-not (Test-Path (Join-Path $App 'bin\sdr-trunk.bat'))) {
Get-File 'https://github.com/DSheirer/sdrtrunk/releases/download/nightly/sdr-trunk-windows-x86_64-vnightly.zip' $tz $null
if (Test-Path $tmp) { Remove-Item $tmp -Recurse -Force }
Write-Host 'Unpacking...'
Expand-Archive -Path $tz -DestinationPath $tmp -Force
$bat = Get-ChildItem $tmp -Recurse -Filter 'sdr-trunk.bat' | Select-Object -First 1
if (-not $bat) { throw 'The SDRTrunk download is not laid out as expected. Nothing was installed.' }
$inner = Split-Path -Parent (Split-Path -Parent $bat.FullName)
if (Test-Path $App) { Remove-Item $App -Recurse -Force }
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $App) | Out-Null
Move-Item $inner $App
Remove-Item $tmp, $tz -Recurse -Force -ErrorAction SilentlyContinue
}

# channels and the voice decoder, as on the Mac. A playlist that is already here is kept as a copy.
$Data = Join-Path $env:USERPROFILE 'SDRTrunk'
foreach ($d in 'playlist', 'jmbe') { New-Item -ItemType Directory -Force -Path (Join-Path $Data $d) | Out-Null }
$pl = Join-Path $Data 'playlist\default.xml'
if (-not (Test-Path $pl)) { Copy-Item (Join-Path $Here 'files\default.xml') $pl }
$jar = Join-Path $Data 'jmbe\jmbe-1.0.9.jar'
Copy-Item (Join-Path $Here 'files\jmbe-1.0.9.jar') $jar -Force

# SDRTrunk's own settings live in the registry, in Java's spelling: "/" before capitals, "//" for a backslash
function ConvertTo-JavaPref([string]$s) {
    $r = New-Object Text.StringBuilder
    foreach ($c in $s.ToCharArray()) {
        if ($c -eq '\') { [void]$r.Append('//') } elseif ($c -eq '/') { [void]$r.Append('\') }
        elseif ($c -cmatch '[A-Z]') { [void]$r.Append('/').Append($c) }
        elseif ([int]$c -lt 32 -or [int]$c -gt 127) { [void]$r.Append(('/u{0:x4}' -f [int]$c)) } else { [void]$r.Append($c) }
    }
    $r.ToString()
}
$prefs = 'HKCU:\Software\JavaSoft\Prefs\io\github\dsheirer\preference'
foreach ($k in 'decoder', 'playback') { if (-not (Test-Path "$prefs\$k")) { New-Item -Path "$prefs\$k" -Force | Out-Null } }
Set-ItemProperty -Path "$prefs\decoder"  -Name 'path.jmbe.library.1.0.0'      -Value (ConvertTo-JavaPref $jar)
Set-ItemProperty -Path "$prefs\playback" -Name 'audio.playback.channel.count' -Value '2'

Say 'SDRTrunk installed, with your channels.' 'Green'

# ---------------------------------------------------------------- icons: desktop, and start at sign-in (no window)
$pyw = Join-Path $Root 'python\pythonw.exe'; $run = Join-Path $Dash 'windows\run.py'
$sh = New-Object -ComObject WScript.Shell
$l = $sh.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'SDR Scanner.lnk'))
$l.TargetPath = $pyw; $l.Arguments = '"' + $run + '"'; $l.WorkingDirectory = $Dash
if (Test-Path (Join-Path $Dash 'windows\scanner.ico')) { $l.IconLocation = (Join-Path $Dash 'windows\scanner.ico') }
$l.Save()
$l = $sh.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'SDR Scanner.lnk'))
$l.TargetPath = $pyw; $l.Arguments = '"' + $run + '" --quiet'; $l.WorkingDirectory = $Dash; $l.Save()

# ---------------------------------------------------------------- let your other devices in: home network and Tailscale only, never the internet
$rule = Get-NetFirewallRule -DisplayName 'SDR Scanner' -ErrorAction SilentlyContinue
if (-not $rule) {
    Write-Host ''
    Write-Host 'Your phone, the Mac and radio.mattlock.ca need to reach this PC on port 8765.'
    Write-Host 'Windows will ask for permission: it opens that one port, for your home network and Tailscale only.'
    $cmd = "New-NetFirewallRule -DisplayName 'SDR Scanner' -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8765 -RemoteAddress LocalSubnet,100.64.0.0/10 -Profile Any"
    try { Start-Process powershell.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "-NoProfile -ExecutionPolicy Bypass -Command `"$cmd`"" } catch { }
    if (Get-NetFirewallRule -DisplayName 'SDR Scanner' -ErrorAction SilentlyContinue) { Say 'Port 8765 is open for your own devices.' 'Green' }
    else { Say 'Not opened: the app works on this PC, but not from your phone or radio.mattlock.ca. Run START HERE again to retry.' 'Yellow' }
}

# ---------------------------------------------------------------- the dongle test
Write-Host ''
Say 'STEP 3 of 3 - Is it the dongle or the Dell dock?' 'Cyan'
if (-not $NoTest) {
    $a = Read-Host 'Test the dongle now? It takes 5 minutes. Press Enter for yes, or type N to skip'
    if ($a -notmatch '^[nN]') { Test-DongleSpeed }
}

Write-Host ''
Write-Host 'Starting the scanner. It opens in your browser: http://localhost:8765' -ForegroundColor Green
Start-Process -FilePath $pyw -ArgumentList ('"' + $run + '"') -WorkingDirectory $Dash
for ($i = 0; $i -lt 40; $i++) { try { Invoke-WebRequest 'http://localhost:8765/meter' -UseBasicParsing -TimeoutSec 3 | Out-Null; break } catch { Start-Sleep -Seconds 1 } }
if ($i -lt 40) { Say 'The scanner is running.' 'Green' } else { Say "It has not answered yet. The reason is in $Dash\dashboard.log" 'Yellow' }
Write-Host 'After this, use the "SDR Scanner" icon on the desktop. It also starts by itself when you sign in.'
