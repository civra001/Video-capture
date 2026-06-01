Set-StrictMode -Version 3.0
$ErrorActionPreference = "Stop"

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$repoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
$pythonExe = Join-Path $repoRoot ".venv\Scripts\python.exe"
$pipelineScript = Join-Path $repoRoot "fastmoss_video_library_pipeline.py"
$packageScript = Join-Path $repoRoot "tools\build_success_video_package.py"

function New-Label {
    param([string]$Text, [int]$X, [int]$Y, [int]$W = 120)
    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Text
    $label.Location = New-Object System.Drawing.Point($X, $Y)
    $label.Size = New-Object System.Drawing.Size($W, 22)
    $label
}

function New-TextBox {
    param([int]$X, [int]$Y, [int]$W = 520, [string]$Text = "")
    $box = New-Object System.Windows.Forms.TextBox
    $box.Location = New-Object System.Drawing.Point($X, $Y)
    $box.Size = New-Object System.Drawing.Size($W, 24)
    $box.Text = $Text
    $box
}

function Append-Log {
    param([System.Windows.Forms.TextBox]$Box, [string]$Text)
    $Box.AppendText($Text + [Environment]::NewLine)
}

function Quote-Arg {
    param([string]$Value)
    '"' + ($Value -replace '"', '\"') + '"'
}

function Read-ResultSummary {
    param([string]$OutputDir)

    $resultDir = Join-Path $OutputDir "result"
    $successCsv = Join-Path $resultDir "successful_videos.csv"
    $retryCsv = Join-Path $resultDir "retry_failed.csv"
    $successCount = 0
    $failedCount = 0

    if (Test-Path $successCsv) {
        $successCount = [Math]::Max(0, @((Import-Csv -LiteralPath $successCsv)).Count)
    }
    if (Test-Path $retryCsv) {
        $failedCount = [Math]::Max(0, @((Import-Csv -LiteralPath $retryCsv)).Count)
    }

    return [PSCustomObject]@{
        SuccessCsv = $successCsv
        RetryCsv = $retryCsv
        SuccessCount = $successCount
        FailedCount = $failedCount
    }
}

function Build-SuccessPackage {
    param(
        [System.Windows.Forms.TextBox]$LogBox,
        [string]$OutputDir
    )

    $summary = Read-ResultSummary $OutputDir
    if (-not (Test-Path $summary.SuccessCsv)) {
        Append-Log $LogBox "Package skipped: result\successful_videos.csv was not found."
        return
    }

    if (-not (Test-Path $packageScript)) {
        Append-Log $LogBox "Package skipped: packager not found: $packageScript"
        return
    }

    $successVideosDir = Join-Path $OutputDir "success_videos"
    $packageArgs = @(
        $packageScript,
        "--success-csv",
        $summary.SuccessCsv,
        "--output-dir",
        $successVideosDir
    )

    Append-Log $LogBox ""
    Append-Log $LogBox "Building success_videos package..."
    Append-Log $LogBox ((Quote-Arg $pythonExe) + " " + (($packageArgs | ForEach-Object { Quote-Arg $_ }) -join " "))

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $pythonExe
    $psi.Arguments = (($packageArgs | ForEach-Object { Quote-Arg $_ }) -join " ")
    $psi.WorkingDirectory = $repoRoot
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
    $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

    $process = [System.Diagnostics.Process]::Start($psi)
    $stdout = $process.StandardOutput.ReadToEnd()
    $stderr = $process.StandardError.ReadToEnd()
    $process.WaitForExit()

    if ($stdout.Trim()) {
        Append-Log $LogBox $stdout.Trim()
    }
    if ($stderr.Trim()) {
        Append-Log $LogBox $stderr.Trim()
    }
    Append-Log $LogBox "Package exit code: $($process.ExitCode)"

    $summary = Read-ResultSummary $OutputDir
    Append-Log $LogBox "Successful videos: $($summary.SuccessCount)"
    Append-Log $LogBox "Failed/retry rows excluded: $($summary.FailedCount)"
    Append-Log $LogBox "success_videos output: $successVideosDir"
}

$form = New-Object System.Windows.Forms.Form
$form.Text = "EchoTik Video Packager"
$form.Size = New-Object System.Drawing.Size(900, 720)
$form.StartPosition = "CenterScreen"

$inputLabel = New-Label "EchoTik files" 18 20
$inputBox = New-TextBox 160 18 570
$inputButton = New-Object System.Windows.Forms.Button
$inputButton.Text = "Choose..."
$inputButton.Location = New-Object System.Drawing.Point(745, 16)
$inputButton.Size = New-Object System.Drawing.Size(90, 28)

$outputLabel = New-Label "Output folder" 18 60
$outputBox = New-TextBox 160 58 570 (Join-Path $repoRoot "video_library\echotik_video_packager_batch")
$outputButton = New-Object System.Windows.Forms.Button
$outputButton.Text = "Choose..."
$outputButton.Location = New-Object System.Drawing.Point(745, 56)
$outputButton.Size = New-Object System.Drawing.Size(90, 28)

$linkColumnLabel = New-Label "Video URL column" 18 100 130
$linkColumnBox = New-TextBox 160 98 320 ""
$linkColumnHint = New-Label "Leave empty to auto-detect" 490 100 170

$playLabel = New-Label "Min play count" 18 140
$playBox = New-TextBox 160 138 100 "0"
$workersLabel = New-Label "Workers" 290 140 70
$workersBox = New-TextBox 360 138 60 "4"
$workersHint = New-Label "default 4, max 8" 430 140 120
$limitLabel = New-Label "Limit" 570 140 50
$limitBox = New-TextBox 620 138 80 ""

$flatCheck = New-Object System.Windows.Forms.CheckBox
$flatCheck.Text = "Put all downloaded videos directly in one videos folder"
$flatCheck.Location = New-Object System.Drawing.Point(160, 175)
$flatCheck.Size = New-Object System.Drawing.Size(320, 24)
$flatCheck.Checked = $true

$retryCheck = New-Object System.Windows.Forms.CheckBox
$retryCheck.Text = "Retry failed only"
$retryCheck.Location = New-Object System.Drawing.Point(490, 175)
$retryCheck.Size = New-Object System.Drawing.Size(150, 24)

$dryRunCheck = New-Object System.Windows.Forms.CheckBox
$dryRunCheck.Text = "Dry run"
$dryRunCheck.Location = New-Object System.Drawing.Point(650, 175)
$dryRunCheck.Size = New-Object System.Drawing.Size(100, 24)

$packageCheck = New-Object System.Windows.Forms.CheckBox
$packageCheck.Text = "Build success_videos package after download"
$packageCheck.Location = New-Object System.Drawing.Point(160, 205)
$packageCheck.Size = New-Object System.Drawing.Size(320, 24)
$packageCheck.Checked = $true

$commandLabel = New-Label "Command" 18 245
$commandBox = New-Object System.Windows.Forms.TextBox
$commandBox.Location = New-Object System.Drawing.Point(160, 243)
$commandBox.Size = New-Object System.Drawing.Size(675, 82)
$commandBox.Multiline = $true
$commandBox.ScrollBars = "Vertical"
$commandBox.ReadOnly = $true

$runButton = New-Object System.Windows.Forms.Button
$runButton.Text = "Start download"
$runButton.Location = New-Object System.Drawing.Point(160, 338)
$runButton.Size = New-Object System.Drawing.Size(130, 34)

$copyButton = New-Object System.Windows.Forms.Button
$copyButton.Text = "Copy command"
$copyButton.Location = New-Object System.Drawing.Point(305, 338)
$copyButton.Size = New-Object System.Drawing.Size(130, 34)

$openButton = New-Object System.Windows.Forms.Button
$openButton.Text = "Open output"
$openButton.Location = New-Object System.Drawing.Point(450, 338)
$openButton.Size = New-Object System.Drawing.Size(130, 34)

$logLabel = New-Label "Run log" 18 390
$logBox = New-Object System.Windows.Forms.TextBox
$logBox.Location = New-Object System.Drawing.Point(160, 390)
$logBox.Size = New-Object System.Drawing.Size(675, 260)
$logBox.Multiline = $true
$logBox.ScrollBars = "Vertical"
$logBox.ReadOnly = $true

function Build-CommandArgs {
    $inputs = @()
    if ($inputBox.Text.Trim()) {
        $inputs = $inputBox.Text -split "\|" | ForEach-Object { $_.Trim() } | Where-Object { $_ }
    }

    $args = @($pipelineScript)
    foreach ($inputPath in $inputs) {
        $args += "--input"
        $args += $inputPath
    }
    $args += "--output-dir"
    $args += $outputBox.Text.Trim()
    if ($linkColumnBox.Text.Trim()) {
        $args += "--link-column"
        $args += $linkColumnBox.Text.Trim()
    }
    $args += "--min-play-count"
    $args += $playBox.Text.Trim()
    $args += "--workers"
    $args += $workersBox.Text.Trim()

    if ($limitBox.Text.Trim()) {
        $args += "--limit"
        $args += $limitBox.Text.Trim()
    }
    if ($flatCheck.Checked) {
        $args += "--flat-videos"
    }
    if ($retryCheck.Checked) {
        $args += "--retry-failed"
    }
    if ($dryRunCheck.Checked) {
        $args += "--dry-run"
    }
    return $args
}

function Refresh-Command {
    $args = Build-CommandArgs
    $commandBox.Text = (Quote-Arg $pythonExe) + " " + (($args | ForEach-Object { Quote-Arg $_ }) -join " ")
}

$inputButton.Add_Click({
    $dialog = New-Object System.Windows.Forms.OpenFileDialog
    $dialog.Title = "Choose EchoTik Excel or CSV files"
    $dialog.Filter = "EchoTik tables (*.xlsx;*.csv)|*.xlsx;*.csv|Excel files (*.xlsx)|*.xlsx|CSV files (*.csv)|*.csv"
    $dialog.Multiselect = $true
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $inputBox.Text = ($dialog.FileNames -join "|")
        Refresh-Command
    }
})

$outputButton.Add_Click({
    $dialog = New-Object System.Windows.Forms.FolderBrowserDialog
    $dialog.Description = "Choose output folder"
    if ($outputBox.Text.Trim() -and (Test-Path $outputBox.Text.Trim())) {
        $dialog.SelectedPath = $outputBox.Text.Trim()
    }
    if ($dialog.ShowDialog() -eq [System.Windows.Forms.DialogResult]::OK) {
        $outputBox.Text = $dialog.SelectedPath
        Refresh-Command
    }
})

$copyButton.Add_Click({
    Refresh-Command
    [System.Windows.Forms.Clipboard]::SetText($commandBox.Text)
})

$openButton.Add_Click({
    if ($outputBox.Text.Trim() -and (Test-Path $outputBox.Text.Trim())) {
        Start-Process explorer.exe -ArgumentList $outputBox.Text.Trim()
    }
})

$runButton.Add_Click({
    try {
        Refresh-Command
        $logBox.Clear()

        if (-not (Test-Path $pythonExe)) {
            throw "Python not found: $pythonExe"
        }
        if (-not (Test-Path $pipelineScript)) {
            throw "Pipeline not found: $pipelineScript"
        }
        if (-not $inputBox.Text.Trim()) {
            throw "Choose at least one Excel file."
        }
        foreach ($inputPath in ($inputBox.Text -split "\|")) {
            if ($inputPath.Trim() -and -not (Test-Path $inputPath.Trim())) {
                throw "Input file not found: $($inputPath.Trim())"
            }
        }
        if ([int]$playBox.Text.Trim() -lt 0) {
            throw "Min play count must be 0 or greater."
        }
        if ([int]$workersBox.Text.Trim() -lt 1) {
            throw "Workers must be 1 or greater."
        }
        if ([int]$workersBox.Text.Trim() -gt 8) {
            throw "Workers must be 8 or less to reduce platform blocking risk."
        }
        if ($limitBox.Text.Trim() -and [int]$limitBox.Text.Trim() -lt 1) {
            throw "Limit must be empty or greater than 0."
        }

        $runButton.Enabled = $false
        Append-Log $logBox "Starting..."
        Append-Log $logBox $commandBox.Text

        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $pythonExe
        $psi.Arguments = ((Build-CommandArgs) | ForEach-Object { Quote-Arg $_ }) -join " "
        $psi.WorkingDirectory = $repoRoot
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.RedirectStandardError = $true
        $psi.StandardOutputEncoding = [System.Text.Encoding]::UTF8
        $psi.StandardErrorEncoding = [System.Text.Encoding]::UTF8

        $process = New-Object System.Diagnostics.Process
        $process.StartInfo = $psi
        $process.EnableRaisingEvents = $true

        $process.add_OutputDataReceived({
            if ($EventArgs.Data) {
                $line = $EventArgs.Data
                [void]$logBox.BeginInvoke([System.Action[string]]{
                    param($message)
                    Append-Log $logBox $message
                }, $line)
            }
        })

        $process.add_ErrorDataReceived({
            if ($EventArgs.Data) {
                $line = $EventArgs.Data
                [void]$logBox.BeginInvoke([System.Action[string]]{
                    param($message)
                    Append-Log $logBox $message
                }, $line)
            }
        })

        $process.add_Exited({
            $exitCode = $process.ExitCode
            [void]$form.BeginInvoke([System.Action]{
                Append-Log $logBox "Exit code: $exitCode"
                if ($exitCode -eq 0 -and $packageCheck.Checked -and -not $dryRunCheck.Checked) {
                    Build-SuccessPackage $logBox $outputBox.Text.Trim()
                }
                elseif ($dryRunCheck.Checked) {
                    Append-Log $logBox "Package skipped: dry run does not create downloaded videos."
                }
                $runButton.Enabled = $true
            })
            $process.Dispose()
        })

        $script:activeProcess = $process
        [void]$process.Start()
        $process.BeginOutputReadLine()
        $process.BeginErrorReadLine()
    }
    catch {
        Append-Log $logBox ("ERROR: " + $_.Exception.Message)
        $runButton.Enabled = $true
    }
})

foreach ($control in @($inputBox, $outputBox, $linkColumnBox, $playBox, $workersBox, $limitBox)) {
    $control.Add_TextChanged({ Refresh-Command })
}
foreach ($control in @($flatCheck, $retryCheck, $dryRunCheck, $packageCheck)) {
    $control.Add_CheckedChanged({ Refresh-Command })
}

$form.Controls.AddRange(@(
    $inputLabel, $inputBox, $inputButton,
    $outputLabel, $outputBox, $outputButton,
    $linkColumnLabel, $linkColumnBox, $linkColumnHint,
    $playLabel, $playBox, $workersLabel, $workersBox, $workersHint, $limitLabel, $limitBox,
    $flatCheck, $retryCheck, $dryRunCheck, $packageCheck,
    $commandLabel, $commandBox,
    $runButton, $copyButton, $openButton,
    $logLabel, $logBox
))

Refresh-Command
[void]$form.ShowDialog()
