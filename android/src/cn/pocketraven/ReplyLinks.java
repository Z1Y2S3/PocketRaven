package cn.pocketraven;

import java.net.URI;
import java.util.regex.Pattern;

final class ReplyLinks {
  static final Pattern URL =
      Pattern.compile("(?i)https?://[^\\s\\p{Z}<>\"'()\\[\\]，。！？；：、（）【】“”]+");

  static String host(String url) {
    if (!url.startsWith("https://") || url.length() > 2048) return "";
    try {
      URI uri = URI.create(url);
      return uri.getHost() == null || uri.getRawUserInfo() != null ? "" : uri.getHost();
    } catch (IllegalArgumentException invalid) {
      return "";
    }
  }

  static String spoken(String answer) {
    if (!URL.matcher(answer).find()) return answer;
    String plain =
        URL.matcher(answer)
            .replaceAll("")
            .replaceAll("\\[([^\\[\\]]+)\\]\\(\\)", "$1")
            .replaceAll("(?<! ) +([，。！？；：、])", "$1")
            .trim();
    return plain.isEmpty() ? "链接已显示在对话中。" : plain;
  }
}
