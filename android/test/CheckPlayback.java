package cn.pocketraven;

import java.io.*;
import java.nio.file.*;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.*;
import java.util.concurrent.atomic.*;

public class CheckPlayback {
  static void require(boolean ok) {
    if (!ok) throw new AssertionError();
  }

  static void await(CountDownLatch latch) {
    try {
      require(latch.await(3, TimeUnit.SECONDS));
    } catch (InterruptedException e) {
      throw new AssertionError(e);
    }
  }

  public static void main(String[] args) throws IOException {
    require(Playback.clip("记下了。", "我在。", 2).equals("synth-note-2.pcm"));
    require(Playback.clip("我在。", "我在。", 0).equals("synth-sample-0.pcm"));
    require(Playback.clip("记下了。周末再聊。", "我在。", 0) == null);
    for (int index = 0; index < 3; index++) {
      require(("synth-hello-" + index + ".pcm").equals(Playback.clip("你好，我在。", "试听", index)));
      require(("synth-here-" + index + ".pcm").equals(Playback.clip("我在。", "试听", index)));
      require(
          ("synth-identity-" + index + ".pcm")
              .equals(Playback.clip("我是口袋渡鸦，你的个人语音助手。", "试听", index)));
      require(Playback.clip("你好，我在。现在是八点。", "试听", index) == null);
    }
    byte[] raw = new byte[9600];
    raw[1] = 64;
    raw[3] = -64;
    float[] clip = Playback.readClip(new ByteArrayInputStream(raw), raw.length);
    require(clip.length == 4800 && clip[0] == .5f && clip[1] == -.5f);
    for (int size : new int[] {0, 9598, 9601, 9602, 960002}) {
      try {
        Playback.readClip(new ByteArrayInputStream(raw), size);
        throw new AssertionError();
      } catch (IOException expected) {
      }
    }
    if (args.length > 0) {
      for (String kind : new String[] {"sample", "note", "hello", "here", "identity"}) {
        for (int i = 0; i < 3; i++) {
          Path file = Paths.get(args[0], "synth-" + kind + "-" + i + ".pcm");
          try (InputStream in = Files.newInputStream(file)) {
            float[] audio = Playback.readClip(in, Files.size(file));
            Playback.prepare(audio, 24000, 0);
            System.out.println(file.getFileName() + " frames=" + audio.length);
          }
        }
      }
    }
    String sentence = "明早八点到北山街，记得带上水和雨伞。";
    String longReply = sentence.repeat(40) + "北山街天气晴朗🌤".repeat(13) + "结束。";
    StringBuilder received = new StringBuilder();
    List<Integer> order = new ArrayList<>();
    AtomicInteger rendered = new AtomicInteger();
    CountDownLatch firstWrite = new CountDownLatch(1);
    CountDownLatch secondReady = new CountDownLatch(1);
    Playback.stream(
        longReply,
        () -> true,
        part -> {
          int n = rendered.incrementAndGet();
          if (n == 1) require(part.equals("明早八点到北山街，"));
          if (n == 2) {
            await(firstWrite);
            secondReady.countDown();
          }
          require(!Character.isHighSurrogate(part.charAt(part.length() - 1)));
          require(part.length() <= 26);
          received.append(part);
          return new float[] {n};
        },
        pcm -> {
          int n = (int) pcm[0];
          if (n == 1) {
            firstWrite.countDown();
            await(secondReady);
          }
          require(rendered.get() <= n + 1);
          order.add(n);
        });
    require(received.toString().equals(longReply) && order.size() == rendered.get());
    for (int i = 0; i < order.size(); i++) require(order.get(i) == i + 1);

    AtomicBoolean live = new AtomicBoolean(true);
    AtomicInteger written = new AtomicInteger();
    Playback.stream(
        longReply,
        live::get,
        part -> new float[1],
        pcm -> {
          written.incrementAndGet();
          live.set(false);
        });
    require(written.get() == 1);
    Playback.stream(
        "。……？？ ！",
        () -> true,
        part -> {
          throw new AssertionError();
        },
        pcm -> {
          throw new AssertionError();
        });
    Playback.stream(
        sentence,
        () -> false,
        part -> {
          throw new AssertionError();
        },
        pcm -> {
          throw new AssertionError();
        });
    try {
      Playback.stream(
          longReply,
          () -> true,
          part -> new float[1],
          pcm -> {
            throw new IllegalStateException("audio device");
          });
      throw new AssertionError();
    } catch (CompletionException expected) {
      require(expected.getCause() instanceof IllegalStateException);
    }
    float[] pcm = new float[2400];
    java.util.Arrays.fill(pcm, .5f);
    Playback.prepare(pcm, 24000, 0);
    require(pcm[0] == 0 && pcm[pcm.length - 1] == 0 && pcm[1200] > .8f && pcm[1200] <= 1);
    try {
      Playback.prepare(new float[] {Float.NaN}, 24000, 0);
      throw new AssertionError();
    } catch (IllegalArgumentException expected) {
    }
    System.out.println(
        "PASS Android playback clips, overlap, ordering, bounded queue, long Unicode, interruption,"
            + " failure and PCM edges");
  }
}
