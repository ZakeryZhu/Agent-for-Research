# Only the selected crop arrives on stdin. No files, clipboard or network.
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
try {
  Add-Type -AssemblyName System.Runtime.WindowsRuntime
  $null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
  $null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]
  $null=[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
  $null=[Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]
  $methods=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod -and $_.GetGenericArguments().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' }
  function Await-Result($op,[Type]$type) {
    $task=$methods[0].MakeGenericMethod($type).Invoke($null,@($op))
    $task.Wait();return $task.Result
  }
  $langs=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
  $lang=$langs | Where-Object LanguageTag -like 'zh-Hans*' | Select-Object -First 1
  if(!$lang){$lang=$langs | Select-Object -First 1}
  if(!$lang){throw 'No installed OCR language'}
  $engine=[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
  $encoded=[Console]::In.ReadToEnd()
  if(!$encoded -or $encoded.Length -gt 16000000){throw 'Crop exceeds the local image limit'}
  $stream=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
  $writer=[Windows.Storage.Streams.DataWriter]::new($stream)
  $writer.WriteBytes([Convert]::FromBase64String($encoded))
  $null=Await-Result $writer.StoreAsync() ([uint32]);$null=$writer.DetachStream();$writer.Dispose();$stream.Seek(0)
  $decoder=Await-Result ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bmp=Await-Result ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $result=Await-Result ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
  $lines=foreach($line in $result.Lines){$line.Text}
  [Console]::Write((@{ok=$true;text=($lines -join [Environment]::NewLine);language=$lang.LanguageTag}|ConvertTo-Json -Compress))
}catch{
  [Console]::Write((@{ok=$false;error=$_.Exception.Message}|ConvertTo-Json -Compress));exit 1
}
