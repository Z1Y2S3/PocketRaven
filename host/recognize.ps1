param([Parameter(Mandatory=$true)][string]$Phrase,[string]$TestInput)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
function Emit($kind,$text='') {
  [Console]::WriteLine((@{kind=$kind;text=$text} | ConvertTo-Json -Compress))
  [Console]::Out.Flush()
}
try {
  Add-Type -AssemblyName System.Speech
  $zh = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object {$_.Culture.Name -eq 'zh-CN'} | Select-Object -First 1
  if (!$zh) { throw 'Chinese recognizer unavailable' }
  $engine = [System.Speech.Recognition.SpeechRecognitionEngine]::new($zh)
  $builder = [System.Speech.Recognition.GrammarBuilder]::new()
  $builder.Culture = $zh.Culture
  $builder.Append($Phrase)
  if ($Phrase -eq "__dictate") { $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new()) } else { $engine.LoadGrammar([System.Speech.Recognition.Grammar]::new($builder)) }
  if ($TestInput) { $engine.SetInputToWaveFile($TestInput) } else { $engine.SetInputToDefaultAudioDevice() }
  Emit 'ready'
  if ($Phrase -eq "__dictate") { $spoken=$engine.Recognize([TimeSpan]::FromSeconds(12)); if($spoken){Emit 'question' $spoken.Text}; Emit 'done'; return }
  $until = [DateTime]::UtcNow.AddMinutes(5)
  while ([DateTime]::UtcNow -lt $until) {
    $heard = $engine.Recognize([TimeSpan]::FromSeconds(2))
    if ($heard -and $heard.Confidence -ge 0.65) {
      Emit 'wake'
      if ($TestInput) {break}
      $engine.UnloadAllGrammars()
      $engine.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
      $question=$engine.Recognize([TimeSpan]::FromSeconds(8))
      if($question){ Emit 'question' $question.Text }
      break
    }
    if ($TestInput) {break}
  }
  Emit 'done'
} catch { Emit 'error' }
finally { if ($engine) {$engine.Dispose()} }
