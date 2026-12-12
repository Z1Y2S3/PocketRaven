package cn.pocketraven;

import android.Manifest;
import android.app.AlertDialog;
import android.content.pm.PackageManager;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.SystemClock;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import com.k2fsa.sherpa.onnx.*;
import java.io.*;
import java.nio.*;
import java.util.Arrays;
import java.util.concurrent.*;

/** Streaming on-device speech. No remote fallback or recording files. */
public final class MainActivity extends RavenScreen {
  static final int RATE = 16000;
  final ExecutorService voice = Executors.newSingleThreadExecutor();
  volatile long version;
  OnlineRecognizer recognizer;
  private VoiceOutput output;

  @Override
  void voiceCheck() {
    recognize(true, true);
  }

  @Override
  void speak(String text) {
    stop();
    if (!active || text.isEmpty()) return;
    android.util.Log.i("RavenVoice", "synthesis_start");
    long session = version;
    VoiceOutput playback =
        new VoiceOutput(
            this, () -> session == version, () -> indicate(session, "停止朗读", false), this::stop);
    output = playback;
    int selected = prefs.getInt("voice", 0);
    spoken = true;
    mic.setText("准备朗读 · 点按停止");
    handler.removeCallbacks(freeModel);
    voice.execute(
        () -> {
          try {
            // Clips keep recognition warm for the next turn. Never load both models together.
            playback.speak(this, text, selected, this::releaseRecognizer);
            ui(
                () -> {
                  if (session == version) stop();
                });
          } catch (Exception | LinkageError e) {
            android.util.Log.w("RavenVoice", "synthesis_failed=" + e.getClass().getSimpleName());
            ui(
                () -> {
                  if (session == version) fallback(text, 0, session);
                });
          }
        });
  }

  // Only the current session may advance or finish the offline system voice.
  private void fallback(String text, int start, long session) {
    String id = session + "-" + start;
    int end = Playback.boundary(text, start, TextToSpeech.getMaxSpeechInputLength());
    try {
      android.speech.tts.Voice voice = tts == null ? null : tts.getVoice();
      if (voice != null
          && "zh".equals(voice.getLocale().getLanguage())
          && !voice.isNetworkConnectionRequired()
          && output.requestFocus()) {
        tts.setAudioAttributes(VoiceOutput.SPEECH);
        tts.setOnUtteranceProgressListener(
            new UtteranceProgressListener() {
              public void onStart(String utterance) {
                if (id.equals(utterance)) indicate(session, "停止朗读", false);
              }

              public void onDone(String utterance) {
                if (id.equals(utterance))
                  ui(
                      () -> {
                        if (session != version) return;
                        if (end < text.length()) fallback(text, end, session);
                        else stop();
                      });
              }

              public void onError(String utterance) {
                if (id.equals(utterance))
                  ui(
                      () -> {
                        if (session == version) playbackFailed();
                      });
              }

              public void onStop(String utterance, boolean interrupted) {
                if (id.equals(utterance))
                  ui(
                      () -> {
                        if (session == version) stop();
                      });
              }
            });
        if (tts.speak(text.substring(start, end), TextToSpeech.QUEUE_FLUSH, null, id)
            == TextToSpeech.SUCCESS) return;
      }
    } catch (RuntimeException error) {
      android.util.Log.w("RavenVoice", "offline_fallback_failed");
    }
    playbackFailed();
  }

  private void playbackFailed() {
    stop();
    tip("朗读已中断，请稍后重试");
  }

  OnlineRecognizer engine() {
    if (recognizer == null) {
      OnlineModelConfig model = new OnlineModelConfig();
      model.setZipformer2Ctc(new OnlineZipformer2CtcModelConfig("model.int8.onnx"));
      model.setTokens("tokens.txt");
      model.setNumThreads(2);
      model.setProvider("cpu");
      OnlineRecognizerConfig config = new OnlineRecognizerConfig();
      config.setFeatConfig(new FeatureConfig(RATE, 80, 0.0f));
      config.setModelConfig(model);
      config.setDecodingMethod("greedy_search");
      config.setEnableEndpoint(true);
      recognizer = new OnlineRecognizer(getAssets(), config);
    }
    return recognizer;
  }

  private void releaseRecognizer() {
    if (recognizer != null) {
      recognizer.release();
      recognizer = null;
    }
  }

  private final Runnable freeModel = () -> voice.execute(this::releaseRecognizer);

  @Override
  void stop() {
    version++;
    if (output != null) {
      output.stop();
      output = null;
      if (tts != null) tts.setOnUtteranceProgressListener(null);
    }
    super.stop();
    handler.removeCallbacks(freeModel);
    if (active) handler.postDelayed(freeModel, 15000);
  }

  @Override
  void startSpeech(boolean wake) {
    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO)
        != PackageManager.PERMISSION_GRANTED) {
      requestPermissions(new String[] {Manifest.permission.RECORD_AUDIO}, wake ? 4 : 1);
      return;
    }
    recognize(wake, false);
  }

  void recognize(boolean wake, boolean test) {
    stop();
    if (!active && !test) {
      long pending = version;
      handler.postDelayed(
          () -> {
            if (active && pending == version) recognize(wake, false);
          },
          350);
      return;
    }
    handler.removeCallbacks(freeModel);
    listening = true;
    long session = version;
    String keyword = test ? "渡鸦" : prefs.getString("wake", "渡鸦");
    mic.setText(test ? "正在离线自检" : "正在准备麦克风…");
    voice.execute(
        () -> {
          if (version != session || voice.isShutdown()) return;
          try {
            boolean acoustic = wake && keyword.equals("渡鸦");
            String text = transcribe(session, wake, keyword, test, acoustic);
            ui(
                () -> {
                  if (version != session || !active) return;
                  stop();
                  if (test) {
                    new AlertDialog.Builder(this)
                        .setTitle(
                            !text.isEmpty() && isNote(text) && text.contains("北山街")
                                ? "离线识别通过"
                                : "请核对识别文字")
                        .setMessage("唤醒与速记 · 合成样本，未开麦克风\n\n" + text)
                        .setNeutralButton("试听回答", (d, w) -> speak("我在。语音测试，" + text))
                        .setPositiveButton("完成", null)
                        .show();
                    return;
                  }
                  if (text == null) {
                    tip("未匹配唤醒词");
                    return;
                  }
                  if (text.isEmpty()) {
                    tip("未听清，请重试");
                    return;
                  }
                  if (editor.length() > 0) {
                    editor.append(text);
                    return;
                  }
                  editor.setText(text);
                  save("turn", true);
                });
          } catch (Exception | LinkageError e) {
            ui(
                () -> {
                  if (version == session) {
                    stop();
                    tip("离线识别不可用，请检查麦克风或语音组件");
                  }
                });
          }
        });
  }

  static String stripWake(String raw, String key) {
    if (key.isEmpty()) return raw;
    return raw.startsWith(key)
        ? raw.substring(key.length()).replaceFirst("^[，。！？、,.!?\\s]+", "")
        : null;
  }

  void indicate(long session, String state, boolean pulse) {
    ui(
        () -> {
          if (!active || session != version) return;
          mic.setText(state);
          if (pulse) mic.performHapticFeedback(android.view.HapticFeedbackConstants.KEYBOARD_TAP);
        });
  }

  String transcribe(long session, boolean wake, String key, boolean test, boolean acoustic)
      throws IOException {
    RavenWake detector = null;
    OnlineStream stream = null;
    AudioRecord input = null;
    try (InputStream file = test ? getAssets().open("command.pcm") : null) {
      if (acoustic) detector = new RavenWake(getAssets());
      else stream = engine().createStream("");
      if (session != version) return "";
      if (!test) {
        int minimum =
            AudioRecord.getMinBufferSize(
                RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        if (minimum <= 0) throw new IllegalStateException();
        input =
            new AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                Math.max(64000, minimum * 2));
        if (session != version) return "";
        input.startRecording();
        if (input.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING)
          throw new IllegalStateException();
        indicate(session, wake ? "等待「" + key + "」 · 请说话" : "正在听 · 点按停止", false);
      }
      long end = SystemClock.elapsedRealtime() + (wake ? 60000 : 14000);
      String prefix = wake && !acoustic ? key : "";
      long firstVoice = 0;
      byte[] bytes = new byte[2560];
      ShortBuffer pcm = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer();
      float[] block = new float[bytes.length / 2];
      while (version == session && SystemClock.elapsedRealtime() < end) {
        int size = test ? file.read(bytes) : input.read(bytes, 0, bytes.length);
        if (session != version) return "";
        if (test && size < 0) break;
        if (size <= 0) throw new IllegalStateException();
        int n = size / 2;
        int peak = 0;
        for (int i = 0; i < n; i++) {
          int sample = pcm.get(i);
          peak = Math.max(peak, Math.abs(sample));
          block[i] = sample / 32768f;
        }
        float[] audio = n == block.length ? block : Arrays.copyOf(block, n);
        if (detector != null) {
          audio = detector.accept(audio);
          if (audio == null) {
            long now = SystemClock.elapsedRealtime();
            if (peak > 950 && firstVoice == 0) firstVoice = now;
            if (!test && firstVoice > 0 && now - firstVoice > 2000) {
              indicate(session, "还没唤醒 · 再说一次「渡鸦」", false);
              firstVoice = -1;
            }
            continue;
          }
          detector.close();
          detector = null;
          if (session != version) return "";
          if (!test) indicate(session, "我在听 · 点按停止", true);
          end = SystemClock.elapsedRealtime() + 14000;
          stream = engine().createStream("");
        }
        if (audio.length > 0) feed(recognizer, stream, audio);
        if (!test && recognizer.isEndpoint(stream)) {
          String text = recognizer.getResult(stream).getText().trim();
          if (!text.isEmpty()) {
            String command = stripWake(text, prefix);
            if (command == null) indicate(session, "未匹配 · 再说一次「" + key + "」", false);
            else if (!command.isEmpty()) return command;
            else {
              // Wake word alone: keep the same recorder open across the pause.
              prefix = "";
              indicate(session, "我在听 · 点按停止", true);
              end = SystemClock.elapsedRealtime() + 14000;
            }
          }
          recognizer.reset(stream);
        }
      }
      if (session != version || stream == null) return "";
      String text = finishText(recognizer, stream);
      return text.isEmpty() ? "" : stripWake(text, prefix);
    } finally {
      if (input != null) {
        if (input.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) input.stop();
        input.release();
      }
      if (stream != null) stream.release();
      if (detector != null) detector.close();
    }
  }

  void feed(OnlineRecognizer model, OnlineStream stream, float[] audio) {
    stream.acceptWaveform(audio, RATE);
    while (model.isReady(stream)) model.decode(stream);
  }

  String finishText(OnlineRecognizer model, OnlineStream stream) {
    stream.acceptWaveform(new float[RATE], RATE);
    stream.inputFinished();
    while (model.isReady(stream)) model.decode(stream);
    return model.getResult(stream).getText().trim();
  }

  @Override
  public void onPause() {
    super.onPause();
    freeModel.run();
  }

  @Override
  public void onDestroy() {
    handler.removeCallbacks(freeModel);
    voice.shutdown();
    super.onDestroy();
  }
}
