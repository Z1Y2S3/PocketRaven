package cn.pocketraven;

import android.content.res.AssetManager;
import com.k2fsa.sherpa.onnx.*;

/** Keep only the last second in RAM so a continuous command survives detection latency. */
final class RavenWake implements AutoCloseable {
  private final KeywordSpotter detector;
  private final OnlineStream stream;
  private final float[] recent = new float[16000];
  private int total;

  RavenWake(AssetManager assets) {
    OnlineModelConfig model = new OnlineModelConfig();
    model.setTransducer(
        new OnlineTransducerModelConfig(
            "wake-encoder.onnx", "wake-decoder.onnx", "wake-joiner.onnx"));
    model.setTokens("wake-tokens.txt");
    model.setNumThreads(1);
    KeywordSpotterConfig config = new KeywordSpotterConfig();
    config.setModelConfig(model);
    config.setFeatConfig(new FeatureConfig(16000, 80, 0));
    config.setKeywordsFile("wake.txt");
    config.setKeywordsScore(1.5f);
    config.setKeywordsThreshold(.25f);
    config.setNumTrailingBlanks(1);
    detector = new KeywordSpotter(assets, config);
    stream = detector.createStream("");
  }

  float[] accept(float[] audio) {
    for (float sample : audio) recent[total++ % recent.length] = sample;
    stream.acceptWaveform(audio, 16000);
    while (detector.isReady(stream)) {
      detector.decode(stream);
      KeywordSpotterResult hit = detector.getResult(stream);
      if (!"渡鸦".equals(hit.getKeyword())) continue;
      float[] stamps = hit.getTimestamps();
      if (stamps.length == 0) return new float[0];
      return tail(recent, total, stamps[stamps.length - 1]);
    }
    return null;
  }

  static float[] tail(float[] recent, int total, float lastPhone) {
    int start = Math.max(total - recent.length, Math.round((lastPhone + .04f) * 16000));
    float[] out = new float[Math.max(0, total - start)];
    for (int i = 0; i < out.length; i++) out[i] = recent[(start + i) % recent.length];
    return out;
  }

  @Override
  public void close() {
    stream.release();
    detector.release();
  }
}
