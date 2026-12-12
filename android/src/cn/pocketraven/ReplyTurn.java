package cn.pocketraven;

/** Only the latest foreground voice question may initiate automatic playback. */
final class ReplyTurn {
  static final String HELLO = "你好，我在。";
  static final String HERE = "我在。";
  static final String IDENTITY = "我是口袋渡鸦，你的个人语音助手。";

  // Match whole utterances like host.assistant.instant_reply, never a request after a greeting.
  static String instantReply(String kind, String text) {
    if (!"turn".equals(kind)) return "";
    String words = text.replaceAll("[\\s\\p{Z}，。！？,.!?]+", "").replaceFirst("^(?:口袋)?渡鸦", "");
    switch (words) {
      case "你好":
      case "您好":
      case "你好呀":
      case "嗨":
      case "哈喽":
        return HELLO;
      case "在吗":
      case "你在吗":
      case "在不在":
      case "你在不在":
        return HERE;
      case "你是谁":
      case "你是谁呀":
      case "你叫什么":
      case "你叫什么名字":
        return IDENTITY;
      default:
        return "";
    }
  }

  private String id = "";
  private long sentAt;
  private boolean waiting, voice;

  void sent(String id, boolean voice, long now) {
    this.id = id;
    sentAt = now;
    waiting = true;
    this.voice = voice;
  }

  boolean current(String id) {
    return !id.isEmpty() && this.id.equals(id);
  }

  void cancelVoice() {
    voice = false;
  }

  boolean finish(String id, long now) {
    if (!waiting || !current(id)) return false;
    waiting = false;
    return voice && now - sentAt < 90000;
  }

  int pollDelay(long now) {
    long elapsed = now - sentAt;
    if (!waiting || elapsed >= 30000) return 3000;
    return elapsed < 5000 ? 350 : 1000;
  }
}
