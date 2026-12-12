# Read the text in every image, GIF/MP4 frame and PDF page with the Windows built-in OCR, then look for addresses,
# keys, tokens and account names in it. Prints file names and the kind of hit, never the matched text.
#   powershell -ExecutionPolicy Bypass -File tools\ocr-scan.ps1 -Root . -Out evidence\local\22-ocr-scan.json
param([string]$Root = (Resolve-Path "$PSScriptRoot\.."), [string]$Out = "")
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
Add-Type -AssemblyName System.Drawing
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics, ContentType = WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 }
$opTask = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$actTask = $methods | Where-Object { $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function Wait-Op($op, [Type]$type) { $t = $opTask.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(-1); $t.Result }
function Wait-Act($op) { $t = $actTask.Invoke($null, @($op)); [void]$t.Wait(-1) }

$engines = @()
foreach ($lang in [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages) {
    if ($lang.LanguageTag -match '^(en|ko)') { $engines += [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang) }
}
if (-not $engines) { throw 'no OCR language available' }

function Read-Png([string]$path) {
    $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($path)) ([Windows.Storage.StorageFile])
    $stream = Wait-Op ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    $decoder = Wait-Op ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
    $bitmap = Wait-Op ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
    $text = foreach ($engine in $engines) {
        if ($bitmap.PixelWidth -le [Windows.Media.Ocr.OcrEngine]::MaxImageDimension -and $bitmap.PixelHeight -le [Windows.Media.Ocr.OcrEngine]::MaxImageDimension) {
            (Wait-Op ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])).Text
        }
    }
    $stream.Dispose()
    ($text -join "`n")
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("ocr-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
$results = New-Object System.Collections.Generic.List[object]
$skip = '\\(\.work|\.terraform|\.git)\\'
try {
    foreach ($item in Get-ChildItem -LiteralPath $Root -Recurse -File | Where-Object { $_.FullName -notmatch $skip }) {
        $rel = $item.FullName.Substring($Root.Length).TrimStart('\')
        $ext = $item.Extension.ToLower()
        $parts = @()
        if ($ext -in '.png', '.jpg', '.jpeg') {
            $img = [System.Drawing.Image]::FromFile($item.FullName)
            $big = $img.Width -gt 2400 -or $img.Height -gt 2400
            if ($big -or $ext -ne '.png') {
                $scale = [Math]::Min(1.0, 2400.0 / [Math]::Max($img.Width, $img.Height))
                $bmp = New-Object System.Drawing.Bitmap $img, ([int]($img.Width * $scale)), ([int]($img.Height * $scale))
                $p = Join-Path $tmp 'img.png'; $bmp.Save($p, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
                $parts += [pscustomobject]@{ part = 'image'; text = (Read-Png $p) }
            } else { $parts += [pscustomobject]@{ part = 'image'; text = (Read-Png $item.FullName) } }
            $img.Dispose()
        } elseif ($ext -in '.mp4', '.webp') {
            $frameDir = Join-Path $tmp ([guid]::NewGuid().ToString())
            New-Item -ItemType Directory -Path $frameDir | Out-Null
            $pattern = Join-Path $frameDir 'frame-%08d.png'
            & ffmpeg -v error -nostdin -i $item.FullName -map '0:v:0' -fps_mode passthrough $pattern
            if ($LASTEXITCODE -ne 0) { throw "Video decoding failed for $rel" }
            $frames = @(Get-ChildItem -LiteralPath $frameDir -Filter 'frame-*.png' | Sort-Object Name)
            if ($frames.Count -eq 0) { throw "No video frames decoded for $rel" }
            for ($i = 0; $i -lt $frames.Count; $i++) {
                $parts += [pscustomobject]@{ part = "frame $($i + 1)/$($frames.Count)"; text = (Read-Png $frames[$i].FullName) }
            }
        } elseif ($ext -eq '.gif') {
            $img = [System.Drawing.Image]::FromFile($item.FullName)
            $dim = New-Object System.Drawing.Imaging.FrameDimension($img.FrameDimensionsList[0])
            $frames = $img.GetFrameCount($dim)
            for ($i = 0; $i -lt $frames; $i++) {
                [void]$img.SelectActiveFrame($dim, $i)
                $p = Join-Path $tmp 'frame.png'; $img.Save($p, [System.Drawing.Imaging.ImageFormat]::Png)
                $parts += [pscustomobject]@{ part = "frame $($i + 1)/$frames"; text = (Read-Png $p) }
            }
            $img.Dispose()
        } elseif ($ext -eq '.pdf') {
            $file = Wait-Op ([Windows.Storage.StorageFile]::GetFileFromPathAsync($item.FullName)) ([Windows.Storage.StorageFile])
            $doc = Wait-Op ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
            for ($i = 0; $i -lt $doc.PageCount; $i++) {
                $page = $doc.GetPage($i)
                $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
                $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
                $options.DestinationWidth = 1600
                Wait-Act ($page.RenderToStreamAsync($stream, $options))
                $p = Join-Path $tmp 'page.png'
                $net = [System.IO.WindowsRuntimeStreamExtensions]::AsStream($stream); $net.Position = 0
                $fs = [IO.File]::Create($p); $net.CopyTo($fs); $fs.Dispose(); $page.Dispose(); $stream.Dispose()
                $parts += [pscustomobject]@{ part = "page $($i + 1)/$($doc.PageCount)"; text = (Read-Png $p) }
            }
        } else { continue }
        foreach ($part in $parts) { $results.Add([pscustomobject]@{ file = $rel; part = $part.part; text = $part.text }) }
    }
} finally { Remove-Item -Recurse -Force -LiteralPath $tmp }
$json = $results | ConvertTo-Json -Depth 3 -Compress
if ($Out) { [IO.File]::WriteAllText($Out, $json, (New-Object Text.UTF8Encoding($false))) } else { $json }
"files $(@($results.file | Sort-Object -Unique).Count), parts $($results.Count), engines $($engines.Count)"
