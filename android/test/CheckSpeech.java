package cn.pocketraven;

public class CheckSpeech {
  static void require(boolean ok) {
    if (!ok) throw new AssertionError();
  }

  static void checkTurns() {
    ReplyTurn turn = new ReplyTurn();
    require(turn.pollDelay(0) == 3000);
    turn.sent("voice", true, 0);
    require(turn.pollDelay(300) < 500);
    require(!turn.finish("different", 320));
    require(turn.finish("voice", 550));
    require(!turn.finish("voice", 600));
    require(turn.pollDelay(650) == 3000);
    turn.sent("old", true, 700);
    turn.sent("text", false, 800);
    require(!turn.finish("old", 850));
    require(!turn.finish("text", 900));
    turn.sent("paused", true, 950);
    turn.cancelVoice();
    require(!turn.finish("paused", 1000));
    turn.sent("offline", true, 1000);
    require(turn.finish("offline", 3000));
    require(!turn.finish("offline", 4000));
    turn.sent("stale", true, 5000);
    require(turn.pollDelay(100000) == 3000);
    require(!turn.finish("stale", 100000));
  }

  public static void main(String[] args) {
    require(ReplyLinks.host("https://example.org/a?q=1").equals("example.org"));
    for (String invalid :
        new String[] {
          "http://example.org", "javascript:alert(1)", "https://user@example.org",
          "https://example.org\\@evil", "https:///tmp", "intent://example.org"
        }) require(ReplyLinks.host(invalid).isEmpty());
    require(ReplyLinks.spoken("见 https://example.org/a?q=1。下文").equals("见。下文"));
    require(ReplyLinks.spoken("参考[新闻](https://example.org/news)，已更新。").equals("参考新闻，已更新。"));
    require(ReplyLinks.spoken("http://example.org").equals("链接已显示在对话中。"));
    require(ReplyLinks.spoken("含有括号（好）").equals("含有括号（好）"));
    int[] migrated = {0, 1, 0, 0, 2, 0};
    for (int i = 0; i < migrated.length; i++) {
      int index = RavenScreen.voiceIndex(i, false);
      require(index == migrated[i]);
      require(RavenScreen.voiceIndex(index, true) == index);
    }
    require(RavenScreen.voiceIndex(-1, false) == 0 && RavenScreen.voiceIndex(9, true) == 0);
    checkTurns();
    String[] notes = {
      "记下周末去北山街散步", "记一下，周末去北山街散步", "请帮我记下，附近有家图书馆", "帮我记明天取快递", "记下来，明天去看看附近有没有花店"
    };
    String[] other = {"记下了吗", "帮我记下了吗", "记下的行程是什么", "帮我记这节课", "周末去哪儿散步"};
    for (String s : notes) if (!RavenScreen.isNote(s)) throw new AssertionError(s);
    for (String s : other) if (RavenScreen.isNote(s)) throw new AssertionError(s);
    if (MainActivity.stripWake("度压我周末去哪", "森林") != null) throw new AssertionError();
    if (!"我周末去哪".equals(MainActivity.stripWake("森林我周末去哪", "森林"))) throw new AssertionError();
    require("".equals(MainActivity.stripWake("森林！", "森林")));
    require("周末去哪".equals(MainActivity.stripWake("森林, 周末去哪", "森林")));
    require("周末去哪".equals(MainActivity.stripWake("周末去哪", "")));
    require(MainActivity.stripWake("今天去森林", "森林") == null);
    if (!java.util.Arrays.equals(
        RavenWake.tail(new float[] {5, 6, 3, 4}, 646, 0f), new float[] {3, 4, 5, 6}))
      throw new AssertionError();
    if (RavenScreen.overlap("周末去哪儿散步", notes[0]) != 2) throw new AssertionError();
    if (RavenScreen.overlap("周末天气怎样", notes[0]) >= 2) throw new AssertionError();
    System.out.println(
        "PASS Android links, voice migration, reply ordering, cancellation, polling, intent, wake"
            + " and lookup");
  }
}
