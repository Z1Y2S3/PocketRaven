package cn.pocketraven;

import android.content.Context;
import android.media.*;
import android.os.SystemClock;
import android.util.Log;
import com.k2fsa.sherpa.onnx.*;
import java.io.*;
import java.nio.file.Files;
import java.util.function.BooleanSupplier;
import java.util.zip.*;
import org.json.*;

/** Synthesis and playback are serialized with microphone work. No network or saved audio. */
final class VoiceOutput {
  static JSONArray voices(Context ctx) throws Exception {
    try (ZipFile apk = new ZipFile(ctx.getApplicationInfo().sourceDir);
        InputStream input = apk.getInputStream(apk.getEntry("assets/synth-voices.json"))) {
      return new JSONArray(
          new BufferedReader(new InputStreamReader(input, java.nio.charset.StandardCharsets.UTF_8))
              .readLine());
    }
  }

  private static synchronized File dictionary(Context ctx) throws IOException {
    File dir = new File(ctx.getNoBackupFilesDir(), "phonemes-v1");
    File ready = new File(dir, "ready");
    if (ready.isFile()) return dir;
    try (ZipFile apk = new ZipFile(ctx.getApplicationInfo().sourceDir);
        ZipInputStream zip =
            new ZipInputStream(apk.getInputStream(apk.getEntry("assets/synth-dictionary.zip")))) {
      ZipEntry entry;
      while ((entry = zip.getNextEntry()) != null) {
        File out = new File(dir, entry.getName());
        if (!out.getCanonicalPath().startsWith(dir.getCanonicalPath() + File.separator))
          throw new IOException();
        Files.createDirectories(out.getParentFile().toPath());
        Files.copy(zip, out.toPath(), java.nio.file.StandardCopyOption.REPLACE_EXISTING);
      }
    }
    if (!ready.createNewFile()) throw new IOException();
    return dir;
  }

  static final AudioAttributes SPEECH =
      new AudioAttributes.Builder()
          .setUsage(AudioAttributes.USAGE_MEDIA)
          .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
          .build();
  private final AudioManager manager;
  private final AudioFocusRequest focus;
  private final BooleanSupplier current;
  private final Runnable playing;
  private AudioTrack track;
  private boolean requested, focused;
  private int frames;
  private float gain;
  private final long start = SystemClock.elapsedRealtime();

  VoiceOutput(Context ctx, BooleanSupplier current, Runnable playing, Runnable lost) {
    this.current = current;
    this.playing = playing;
    manager = ctx.getSystemService(AudioManager.class);
    focus =
        new AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(SPEECH)
            .setWillPauseWhenDucked(true)
            .setOnAudioFocusChangeListener(
                change -> {
                  if (change < 0 && current.getAsBoolean()) lost.run();
                },
                new android.os.Handler(ctx.getMainLooper()))
            .build();
  }

  // Fallback is only safe before the first write. Never repeat a partially spoken reply.
  synchronized boolean requestFocus() {
    if (!current.getAsBoolean() || frames != 0) return false;
    if (!requested) {
      requested = true;
      focused = manager.requestAudioFocus(focus) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED;
    }
    return focused;
  }

  synchronized void stop() {
    if (track != null && track.getState() == AudioTrack.STATE_INITIALIZED) {
      track.pause();
      track.flush();
    }
    if (focused) {
      manager.abandonAudioFocusRequest(focus);
      focused = false;
    }
  }

  void speak(Context ctx, String text, int index, Runnable beforeSynthesis) throws Exception {
    if (!current.getAsBoolean()) return;
    JSONObject preset = voices(ctx).getJSONObject(index);
    String clip = Playback.clip(text, preset.getString("sample"), index);
    try {
      if (clip != null) {
        try (ZipFile apk = new ZipFile(ctx.getApplicationInfo().sourceDir)) {
          ZipEntry entry = apk.getEntry("assets/" + clip);
          if (entry == null) throw new IOException("missing clip");
          try (InputStream in = apk.getInputStream(entry)) {
            write(Playback.readClip(in, entry.getSize()), 24000);
          }
        }
      } else {
        if (!current.getAsBoolean()) return;
        beforeSynthesis.run();
        generate(ctx, text, index, preset);
      }
      if (!current.getAsBoolean()) return;
      if (frames == 0) throw new IllegalStateException("empty audio");
      long until = SystemClock.elapsedRealtime() + 2000;
      while (current.getAsBoolean() && track.getPlaybackHeadPosition() < frames) {
        if (SystemClock.elapsedRealtime() >= until)
          throw new IllegalStateException("drain timeout");
        SystemClock.sleep(15);
      }
      if (current.getAsBoolean())
        Log.i("RavenVoice", "played_frames=" + frames + " underruns=" + track.getUnderrunCount());
    } finally {
      synchronized (this) {
        if (track != null) {
          track.release();
          track = null;
        }
      }
    }
  }

  private void generate(Context ctx, String text, int index, JSONObject preset) throws Exception {
    File dir = dictionary(ctx);
    OfflineTtsKokoroModelConfig kokoro = new OfflineTtsKokoroModelConfig();
    kokoro.setModel("synth-model.int8.onnx");
    kokoro.setVoices("synth-voices.bin");
    kokoro.setTokens("synth-tokens.txt");
    kokoro.setLexicon("synth-lexicon-zh.txt,synth-lexicon-us-en.txt");
    kokoro.setDataDir(new File(dir, "espeak-ng-data").getAbsolutePath());
    kokoro.setDictDir(new File(dir, "dict").getAbsolutePath());
    OfflineTtsModelConfig model = new OfflineTtsModelConfig();
    model.setKokoro(kokoro);
    model.setNumThreads(3);
    OfflineTtsConfig cfg = new OfflineTtsConfig();
    cfg.setModel(model);
    cfg.setRuleFsts("synth-date-zh.fst,synth-number-zh.fst,synth-phone-zh.fst");
    if (!current.getAsBoolean()) return;
    Log.i("RavenVoice", "synthesis_init");
    OfflineTts engine = new OfflineTts(ctx.getAssets(), cfg);
    Log.i("RavenVoice", "synthesis_ready");
    try {
      int rate = (int) Math.round(engine.sampleRate() * preset.getDouble("pitch"));
      float speed = (float) preset.getDouble("speed");
      Playback.stream(
          text,
          current,
          phrase -> engine.generate(phrase, index, speed).getSamples(),
          pcm -> write(pcm, rate));
    } finally {
      engine.release();
    }
  }

  private AudioTrack open(int rate) {
    int min =
        AudioTrack.getMinBufferSize(
            rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_FLOAT);
    if (min <= 0 || !requestFocus()) throw new IllegalStateException("audio unavailable");
    return new AudioTrack.Builder()
        .setAudioAttributes(SPEECH)
        .setAudioFormat(
            new AudioFormat.Builder()
                .setSampleRate(rate)
                .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
                .build())
        .setTransferMode(AudioTrack.MODE_STREAM)
        .setBufferSizeInBytes(Math.max(min, rate / 2))
        .build();
  }

  private void write(float[] pcm, int rate) {
    gain = Playback.prepare(pcm, rate, gain);
    long progress = SystemClock.elapsedRealtime();
    for (int off = 0; off < pcm.length; ) {
      synchronized (this) {
        if (!current.getAsBoolean()) return;
        if (track == null) track = open(rate);
        int n = track.write(pcm, off, pcm.length - off, AudioTrack.WRITE_NON_BLOCKING);
        if (n < 0) throw new IllegalStateException("audio write failed");
        if (n > 0) {
          if (frames == 0) {
            track.play();
            playing.run();
            Log.i("RavenVoice", "play_request_ms=" + (SystemClock.elapsedRealtime() - start));
          }
          frames += n;
          off += n;
          progress = SystemClock.elapsedRealtime();
          continue;
        }
      }
      if (SystemClock.elapsedRealtime() - progress > 2000)
        throw new IllegalStateException("write timeout");
      SystemClock.sleep(10);
    }
  }
}
