package cn.pocketraven;

import java.io.*;
import java.nio.*;
import java.util.concurrent.*;
import java.util.function.*;

/** Render one phrase ahead while the previous phrase is being written. */
final class Playback {
  static String clip(String text, String sample, int index) {
    if (text.equals("记下了。")) return "synth-note-" + index + ".pcm";
    if (text.equals(sample)) return "synth-sample-" + index + ".pcm";
    if (text.equals(ReplyTurn.HELLO)) return "synth-hello-" + index + ".pcm";
    if (text.equals(ReplyTurn.HERE)) return "synth-here-" + index + ".pcm";
    if (text.equals(ReplyTurn.IDENTITY)) return "synth-identity-" + index + ".pcm";
    return null;
  }

  static float[] readClip(InputStream source, long bytes) throws IOException {
    if (bytes < 9600 || bytes > 960000 || bytes % 2 != 0)
      throw new IOException("invalid clip size");
    byte[] raw = new byte[(int) bytes];
    new DataInputStream(source).readFully(raw);
    ShortBuffer samples = ByteBuffer.wrap(raw).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer();
    float[] pcm = new float[samples.remaining()];
    for (int i = 0; i < pcm.length; i++) pcm[i] = samples.get() / 32768f;
    return pcm;
  }

  static void stream(
      String text,
      BooleanSupplier active,
      Function<String, float[]> render,
      Consumer<float[]> write) {
    ExecutorService writer = Executors.newSingleThreadExecutor();
    CompletableFuture<Void> playing = CompletableFuture.completedFuture(null);
    try {
      for (int start = 0; start < text.length() && active.getAsBoolean(); ) {
        if (playing.isDone()) playing.join();
        int end = boundary(text, start, start == 0 && text.length() > 20 ? 16 : 26);
        String phrase = text.substring(start, end).trim();
        start = end;
        if (phrase.codePoints().noneMatch(Character::isLetterOrDigit)) continue;
        float[] pcm = render.apply(phrase);
        playing.join();
        if (!active.getAsBoolean()) break;
        playing =
            CompletableFuture.runAsync(
                () -> {
                  if (active.getAsBoolean()) write.accept(pcm);
                },
                writer);
      }
    } finally {
      writer.shutdown();
      playing.join();
    }
  }

  static int boundary(String text, int start, int limit) {
    int end = start + Math.min(limit, text.length() - start);
    if (end == text.length()) return end;
    for (int i = end; i >= start + 7; i--) {
      if ("。！？；，、：,;!?\n \t".indexOf(text.charAt(i - 1)) >= 0) return i;
    }
    if (Character.isHighSurrogate(text.charAt(end - 1))) end--;
    return end;
  }

  // Hold the gain across phrases unless the next one would clip. Soften 4ms at both edges.
  static float prepare(float[] pcm, int rate, float gain) {
    float peak = 0;
    for (float v : pcm) peak = Math.max(peak, Math.abs(v));
    if (!Float.isFinite(peak) || peak < .001f) throw new IllegalArgumentException("empty audio");
    gain = gain == 0 ? .88f / peak : Math.min(gain, .98f / peak);
    for (int i = 0; i < pcm.length; i++) pcm[i] *= gain;
    int fade = Math.min(rate / 250, pcm.length / 2);
    for (int i = 0; i < fade; i++) {
      float scale = (float) i / fade;
      pcm[i] *= scale;
      pcm[pcm.length - 1 - i] *= scale;
    }
    return gain;
  }
}
