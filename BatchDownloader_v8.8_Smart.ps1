# Batch Video Downloader v8.8 (Smart)
# Улучшенные заголовки для "голых" ссылок, умное имя файла из параметра file= и детальный лог ошибок curl.

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$script:cancelDownload = $false
$script:logFile = $null

# ---------- Умный парсер ----------

function Get-FileNameFromUrl {
    param([string]$url)
    try {
        # Проверяем, есть ли параметр file= в URL (часто бывает на видео-хостингах)
        if ($url -match 'file=([^&]+)') {
            $decoded = [System.Uri]::UnescapeDataString($matches[1])
            $fileName = [System.IO.Path]::GetFileName($decoded)
            if ($fileName -and $fileName.Contains('.')) { 
                return $fileName 
            }
        }

        $uri = [System.Uri]$url
        $path = $uri.AbsolutePath
        $parts = $path -split '/' | Where-Object { $_ -ne '' }
        if ($parts.Count -ge 2) { return "$($parts[-2])-$($parts[-1])" }
        elseif ($parts.Count -eq 1) { return $parts[0] }
    } catch {}
    return "video.mp4"
}

function Get-GroupKey {
    param([string]$url)
    $base = $url -split '\?' | Select-Object -First 1
    $base = $base -replace '\d+(?=\.[a-zA-Z0-9]+$)', ''
    return $base.ToLower()
}

function Parse-SmartCurl {
    param([string]$cmd)
    $cmd = $cmd -replace '^\s*curl(?:\.exe)?\s+', ''
    $cmd = $cmd.Trim()

    $url = $null
    if ($cmd -match '(https?://[^\s"''\\]+)') {
        $url = $matches[1]
    } else {
        if ($cmd -match '^"([^"]+)"') { $url = $matches[1] }
        elseif ($cmd -match "^'([^']+)'" ) { $url = $matches[1] }
    }
    if (-not $url) { return $null }
    
    $url = $url.Trim().Trim('"', "'")

    $headers = @{}
    $hMatches = [regex]::Matches($cmd, '-H\s+["'']([^"'']+)["'']')
    foreach ($m in $hMatches) {
        $hVal = $m.Groups[1].Value
        if ($hVal -match '^([^:]+):\s*(.+)$') {
            $key = $matches[1].Trim()
            $val = $matches[2].Trim()
            if ($key -ieq 'range') { $key = 'Range' }
            $headers[$key] = $val
        }
    }

    $range = $null
    if ($headers.ContainsKey('Range')) {
        $range = $headers['Range']
        $headers.Remove('Range') 
    }

    return @{
        Type = "Curl"
        Url = $url
        Range = $range
        Headers = $headers
        OutputFile = Get-FileNameFromUrl -url $url
    }
}

function Get-SmartTasks {
    param([string]$RawText)
    
    $cleanText = $RawText -replace '\\\s*\r?\n', ' '
    $cleanText = $cleanText -replace '\^\s*\r?\n', ' '
    
    $tasks = [System.Collections.ArrayList]@()
    $foundUrls = @{}

    $lines = $cleanText -split '\r?\n'
    $currentCmd = ""
    
    foreach ($line in $lines) {
        if ($line -match '(?i)^\s*curl(?:\.exe)?\s+') {
            if ($currentCmd) { 
                $parsed = Parse-SmartCurl -cmd $currentCmd
                if ($parsed) { 
                    $null = $tasks.Add($parsed)
                    $foundUrls[$parsed.Url.ToLower()] = $true
                }
            }
            $currentCmd = $line
        } elseif ($currentCmd) {
            $currentCmd += " $line"
        }
    }
    if ($currentCmd) {
        $parsed = Parse-SmartCurl -cmd $currentCmd
        if ($parsed) { 
            $null = $tasks.Add($parsed)
            $foundUrls[$parsed.Url.ToLower()] = $true
        }
    }

    $mediaPattern = 'https?://[^\s"''<>]+?\.(mp4|mkv|webm|m3u8|ts|mp3|flac|aac|mov)(\?[^\s"''<>]*)?'
    $urlMatches = [regex]::Matches($cleanText, $mediaPattern, 'IgnoreCase')
    
    foreach ($match in $urlMatches) {
        $url = $match.Value
        $normalizedUrl = $url.ToLower()
        if (-not $foundUrls.ContainsKey($normalizedUrl)) {
            $foundUrls[$normalizedUrl] = $true
            # Добавляем расширенные заголовки браузера для обхода простых защит
            $null = $tasks.Add(@{
                Type    = "RawUrl"
                Url     = $url
                Range   = $null
                Headers = @{ 
                    "User-Agent" = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                    "Accept" = "*/*"
                    "Accept-Language" = "en-US,en;q=0.9,ru;q=0.8"
                    "Sec-Fetch-Dest" = "video"
                    "Sec-Fetch-Mode" = "no-cors"
                }
                OutputFile = Get-FileNameFromUrl -url $url
            })
        }
    }
    
    return ,$tasks
}

# ---------- Утилиты ----------

function Get-UniqueFilePath {
    param([string]$path)
    if (-not (Test-Path $path)) { return $path }
    $dir = [System.IO.Path]::GetDirectoryName($path)
    $base = [System.IO.Path]::GetFileNameWithoutExtension($path)
    $ext = [System.IO.Path]::GetExtension($path)
    $i = 1
    do {
        $newPath = Join-Path $dir "${base}_$i$ext"
        $i++
    } while (Test-Path $newPath)
    return $newPath
}

function Add-Log {
    param([string]$msg)
    $timestamp = Get-Date -Format "HH:mm:ss"
    $line = "[$timestamp] $msg"
    $log.AppendText("$line`r`n")
    $log.SelectionStart = $log.TextLength
    $log.ScrollToCaret()
    if ($script:logFile) {
        try { Add-Content -Path $script:logFile -Value $line -ErrorAction SilentlyContinue } catch {}
    }
}

function Invoke-CurlSafe {
    param([string]$curlExe, [string]$url, [hashtable]$headers, [string]$range, [string]$outFile)
    
    if ([string]::IsNullOrWhiteSpace($url)) {
        Add-Log "ERROR: Empty URL provided"
        return 99
    }
    
    $argsList = [System.Collections.ArrayList]@('-s', '-S', '-L', '-k', '-f')
    
    foreach ($key in $headers.Keys) {
        $null = $argsList.Add('-H')
        $headerValue = "{0}: {1}" -f $key, $headers[$key]
        $null = $argsList.Add($headerValue)
    }
    if ($range) {
        $null = $argsList.Add('-H')
        $null = $argsList.Add("Range: $range")
    }
    $null = $argsList.Add('-o')
    $null = $argsList.Add($outFile)
    $null = $argsList.Add($url)

    # Захватываем вывод curl (и ошибки тоже)
    $curlOutput = & $curlExe @argsList 2>&1
    $exitCode = $LASTEXITCODE
    
    if ($exitCode -ne 0) {
        $errorMsg = ($curlOutput | Out-String).Trim()
        Add-Log "  CURL ERROR (code $exitCode): $errorMsg"
    }
    
    return $exitCode
}

function DownloadAndMergeParts {
    param(
        [System.Collections.ArrayList]$parts,
        [string]$outputDir,
        [string]$curlExe,
        [bool]$alwaysMerge,
        [string]$groupName
    )

    if ($parts.Count -gt 1 -or $alwaysMerge) {
        $sortedParts = @($parts | Sort-Object {
            if ($_.Range -match 'bytes=(\d+)-') { [int64]$matches[1] } 
            elseif ($_.Url -match '(\d+)(?=\.[a-zA-Z0-9]+$)') { [int64]$matches[1] }
            else { 0 }
        })

        $firstPart = $sortedParts[0]
        if ($firstPart.Range -and $firstPart.Range -notmatch 'bytes=0-') {
            Add-Log "WARNING: The first part does not start from byte 0. The file might be unplayable."
        }

        $tempFiles = @()
        $partCount = $sortedParts.Count
        Add-Log "Merging $partCount parts into: $groupName"

        for ($i = 0; $i -lt $sortedParts.Count; $i++) {
            if ($script:cancelDownload) { break }
            
            $part = $sortedParts[$i]
            $currentPartNum = $i + 1

            if ([string]::IsNullOrWhiteSpace($part.Url)) {
                Add-Log "  ERROR: Part $currentPartNum has empty URL"
                foreach ($f in $tempFiles) { if (Test-Path $f) { Remove-Item $f -Force } }
                return $null
            }

            $tempFile = Join-Path $outputDir "temp_part_$currentPartNum.part"
            $tempFile = Get-UniqueFilePath -path $tempFile

            Add-Log "  Downloading part $currentPartNum of $partCount..."
            
            $exitCode = Invoke-CurlSafe -curlExe $curlExe -url $part.Url -headers $part.Headers -range $part.Range -outFile $tempFile
            
            if ($exitCode -ne 0) {
                Add-Log "  ERROR downloading part. Removing temporary file."
                if (Test-Path $tempFile) { Remove-Item $tempFile -Force }
                foreach ($f in $tempFiles) { if (Test-Path $f) { Remove-Item $f -Force } }
                return $null
            }

            if (Test-Path $tempFile) {
                $fileSize = (Get-Item $tempFile).Length
                if ($fileSize -lt 10240 -and $partCount -eq 1) {
                    Add-Log "  WARNING: Downloaded file is too small ($fileSize bytes). Might be an error page."
                }
                $tempFiles += $tempFile
            } else {
                Add-Log "  ERROR: temporary file not created"
                return $null
            }
            
            [System.Windows.Forms.Application]::DoEvents()
        }

        if ($script:cancelDownload) {
            Add-Log "Merge cancelled. Cleaning up."
            foreach ($f in $tempFiles) { if (Test-Path $f) { Remove-Item $f -Force } }
            return $null
        }

        $outPath = Join-Path $outputDir $groupName
        $outPath = Get-UniqueFilePath -path $outPath
        Add-Log "Merging parts into $outPath..."

        try {
            $bufferSize = 1MB
            $buffer = New-Object byte[] $bufferSize
            $outStream = [System.IO.File]::OpenWrite($outPath)

            foreach ($f in $tempFiles) {
                $inStream = [System.IO.File]::OpenRead($f)
                while (($read = $inStream.Read($buffer, 0, $bufferSize)) -gt 0) {
                    $outStream.Write($buffer, 0, $read)
                }
                $inStream.Close()
                [System.Windows.Forms.Application]::DoEvents()
            }
            $outStream.Close()
            Add-Log "Merge completed: $outPath"
        } catch {
            Add-Log "ERROR during merge: $_"
            if (Test-Path $outPath) { Remove-Item $outPath -Force }
            return $null
        } finally {
            foreach ($f in $tempFiles) { if (Test-Path $f) { Remove-Item $f -Force } }
        }
        return $outPath
    } else {
        $part = $parts[0]
        
        if ([string]::IsNullOrWhiteSpace($part.Url)) {
            Add-Log "ERROR: Single part has empty URL"
            return $null
        }
        
        if ($part.Range -and $part.Range -notmatch 'bytes=0-') {
            Add-Log "WARNING: Single part does not start from byte 0. The file will be a fragment."
        }

        $outPath = Join-Path $outputDir $groupName
        $outPath = Get-UniqueFilePath -path $outPath

        Add-Log "Downloading single file: $groupName"
        $exitCode = Invoke-CurlSafe -curlExe $curlExe -url $part.Url -headers $part.Headers -range $part.Range -outFile $outPath
        
        if ($exitCode -ne 0) {
            Add-Log "ERROR downloading. Removing possible error page."
            if (Test-Path $outPath) { Remove-Item $outPath -Force }
            return $null
        }
        return $outPath
    }
}

# ---------- GUI ----------

$form = New-Object System.Windows.Forms.Form
$form.Text = "Batch Video Downloader v8.8 (Smart)"
$form.Size = New-Object System.Drawing.Size(850, 700)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.Font = New-Object System.Drawing.Font("Segoe UI", 9)

$label = New-Object System.Windows.Forms.Label
$label.Text = "Paste cURL commands, raw media links, or any text with URLs:"
$label.Location = New-Object System.Drawing.Point(15, 15)
$label.Size = New-Object System.Drawing.Size(800, 25)
$form.Controls.Add($label)

$textBox = New-Object System.Windows.Forms.TextBox
$textBox.Multiline = $true
$textBox.ScrollBars = "Vertical"
$textBox.Location = New-Object System.Drawing.Point(15, 45)
$textBox.Size = New-Object System.Drawing.Size(800, 150)
$textBox.Font = New-Object System.Drawing.Font("Consolas", 9)
$form.Controls.Add($textBox)

$lblFolder = New-Object System.Windows.Forms.Label
$lblFolder.Text = "Save folder:"
$lblFolder.Location = New-Object System.Drawing.Point(15, 210)
$lblFolder.Size = New-Object System.Drawing.Size(80, 25)
$form.Controls.Add($lblFolder)

$txtFolder = New-Object System.Windows.Forms.TextBox
$txtFolder.Text = (Get-Location).Path
$txtFolder.Location = New-Object System.Drawing.Point(100, 210)
$txtFolder.Size = New-Object System.Drawing.Size(600, 25)
$form.Controls.Add($txtFolder)

$btnFolder = New-Object System.Windows.Forms.Button
$btnFolder.Text = "Browse..."
$btnFolder.Location = New-Object System.Drawing.Point(710, 208)
$btnFolder.Size = New-Object System.Drawing.Size(100, 30)
$form.Controls.Add($btnFolder)
$btnFolder.Add_Click({
    $folder = New-Object System.Windows.Forms.FolderBrowserDialog
    $folder.SelectedPath = $txtFolder.Text
    if ($folder.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $txtFolder.Text = $folder.SelectedPath
    }
})

$chkMerge = New-Object System.Windows.Forms.CheckBox
$chkMerge.Text = "Always merge parts (if multiple)"
$chkMerge.Location = New-Object System.Drawing.Point(15, 250)
$chkMerge.Size = New-Object System.Drawing.Size(200, 20)
$chkMerge.Checked = $true
$form.Controls.Add($chkMerge)

$btnPaste = New-Object System.Windows.Forms.Button
$btnPaste.Text = "Paste (Ctrl+V)"
$btnPaste.Location = New-Object System.Drawing.Point(15, 280)
$btnPaste.Size = New-Object System.Drawing.Size(110, 30)
$form.Controls.Add($btnPaste)
$btnPaste.Add_Click({
    try {
        $clip = [System.Windows.Forms.Clipboard]::GetText()
        if ($clip) { $textBox.Text = $clip }
        else { [System.Windows.Forms.MessageBox]::Show("Clipboard is empty") }
    } catch { [System.Windows.Forms.MessageBox]::Show("Clipboard error") }
})

$btnClearInput = New-Object System.Windows.Forms.Button
$btnClearInput.Text = "Clear input"
$btnClearInput.Location = New-Object System.Drawing.Point(135, 280)
$btnClearInput.Size = New-Object System.Drawing.Size(100, 30)
$form.Controls.Add($btnClearInput)
$btnClearInput.Add_Click({ $textBox.Clear() })

$btnClearLog = New-Object System.Windows.Forms.Button
$btnClearLog.Text = "Clear log"
$btnClearLog.Location = New-Object System.Drawing.Point(245, 280)
$btnClearLog.Size = New-Object System.Drawing.Size(100, 30)
$form.Controls.Add($btnClearLog)
$btnClearLog.Add_Click({ $log.Clear() })

$btnDownload = New-Object System.Windows.Forms.Button
$btnDownload.Text = "Download all"
$btnDownload.Location = New-Object System.Drawing.Point(540, 280)
$btnDownload.Size = New-Object System.Drawing.Size(120, 30)
$form.Controls.Add($btnDownload)

$btnCancel = New-Object System.Windows.Forms.Button
$btnCancel.Text = "Cancel"
$btnCancel.Location = New-Object System.Drawing.Point(680, 280)
$btnCancel.Size = New-Object System.Drawing.Size(100, 30)
$btnCancel.Enabled = $false
$form.Controls.Add($btnCancel)
$btnCancel.Add_Click({ $script:cancelDownload = $true })

$log = New-Object System.Windows.Forms.TextBox
$log.Multiline = $true
$log.ScrollBars = "Vertical"
$log.ReadOnly = $true
$log.BackColor = [System.Drawing.Color]::Black
$log.ForeColor = [System.Drawing.Color]::LightGreen
$log.Font = New-Object System.Drawing.Font("Consolas", 9)
$log.Location = New-Object System.Drawing.Point(15, 320)
$log.Size = New-Object System.Drawing.Size(810, 330)
$form.Controls.Add($log)

$textBox.Add_KeyDown({
    if ($_.Control -and $_.KeyCode -eq 'V') {
        try {
            $clip = [System.Windows.Forms.Clipboard]::GetText()
            if ($clip) { $textBox.SelectedText = $clip }
        } catch {}
        $_.SuppressKeyPress = $true
    }
    if ($_.KeyCode -eq 'Enter' -and $_.Control) {
        $btnDownload.PerformClick()
        $_.SuppressKeyPress = $true
    }
})

# ---------- Основной обработчик ----------

$btnDownload.Add_Click({
    $script:cancelDownload = $false
    $btnCancel.Enabled = $true
    $btnDownload.Enabled = $false
    $log.Clear()

    try {
        $scriptRoot = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
        $logDir = Join-Path $scriptRoot "logs"
        if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir -Force | Out-Null }
        
        $logName = "download_log_$(Get-Date -Format 'yyyy-MM-dd_HH-mm-ss').txt"
        $script:logFile = Join-Path $logDir $logName
        New-Item -Path $script:logFile -ItemType File -Force -ErrorAction Stop | Out-Null
        Add-Log "Log file: $script:logFile"
    } catch {
        $script:logFile = $null
        Add-Log "WARNING: Could not create log file."
    }

    $commandsText = $textBox.Text.Trim()
    if (-not $commandsText) {
        Add-Log "ERROR: No text pasted."
        $btnCancel.Enabled = $false; $btnDownload.Enabled = $true; return
    }

    $workingDir = $txtFolder.Text
    if (-not (Test-Path $workingDir)) {
        try { New-Item -ItemType Directory -Path $workingDir -Force | Out-Null }
        catch { Add-Log "ERROR: Cannot create folder $workingDir"; $btnCancel.Enabled=$false; $btnDownload.Enabled=$true; return }
    }

    $curlPath = (Get-Command curl.exe -ErrorAction SilentlyContinue).Source
    if (-not $curlPath) {
        Add-Log "ERROR: curl.exe not found."
        $btnCancel.Enabled = $false; $btnDownload.Enabled = $true; return
    }

    Add-Log "Analyzing text..."
    $tasks = Get-SmartTasks -RawText $commandsText
    
    if ($tasks -isnot [System.Collections.IList]) {
        $tasks = @($tasks)
    }
    
    if ($tasks.Count -eq 0) {
        Add-Log "ERROR: No valid cURL commands or media URLs found."
        $btnCancel.Enabled = $false; $btnDownload.Enabled = $true; return
    }
    Add-Log "Found $($tasks.Count) task(s)."
    Add-Log "Saving to: $workingDir"

    $groups = @{}
    foreach ($t in $tasks) {
        $key = Get-GroupKey -url $t.Url
        if (-not $groups.ContainsKey($key)) { 
            $groups[$key] = [System.Collections.ArrayList]@()
        }
        $null = $groups[$key].Add($t)
    }
    Add-Log "Grouped into $($groups.Count) unique file(s)."

    $completed = 0
    $failed = 0
    $alwaysMerge = $chkMerge.Checked

    foreach ($key in $groups.Keys) {
        if ($script:cancelDownload) { break }

        $parts = $groups[$key]
        $groupName = $parts[0].OutputFile
        if (-not [System.IO.Path]::GetExtension($groupName)) { $groupName += ".mp4" }
        
        Add-Log "Processing: $groupName (parts: $($parts.Count))"

        $resultPath = DownloadAndMergeParts -parts $parts -outputDir $workingDir -curlExe $curlPath -alwaysMerge $alwaysMerge -groupName $groupName

        if ($resultPath) {
            Add-Log "Successfully saved: $resultPath"
            $completed++
        } else {
            Add-Log "Failed to process $groupName"
            $failed++
        }
        [System.Windows.Forms.Application]::DoEvents()
    }

    Add-Log "ALL DONE. Completed: $completed, Failed: $failed"
    $btnCancel.Enabled = $false
    $btnDownload.Enabled = $true

    if ($completed -gt 0) {
        try {
            $notify = New-Object System.Windows.Forms.NotifyIcon
            $notify.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon((Get-Process -Id $pid).Path)
            $notify.BalloonTipText = "$completed files downloaded, $failed failed."
            $notify.BalloonTipTitle = "Download finished"
            $notify.Visible = $true
            $notify.ShowBalloonTip(3000)
            Start-Sleep -Milliseconds 3500
            $notify.Dispose()
        } catch {}
    }
})

$form.Add_FormClosing({ $script:logFile = $null })
$form.ShowDialog()