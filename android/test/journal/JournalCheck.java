package cn.pocketraven;

import android.os.SystemClock;
import java.util.*;
import org.json.*;

public class JournalCheck {
  static void check(boolean v, String desc) {
    if (!v) throw new AssertionError(desc);
  }

  static final String room = "main", scene = "非工作";

  static void iterate(Journal db, Peer p) throws Exception {
    db.sync(p, new Journal.Progress(), () -> true);
  }

  static JSONObject find(Journal db, String id, String scope) throws Exception {
    for (JSONObject r : db.latest("", scope, room)) if (r.getString("id").equals(id)) return r;
    throw new AssertionError("missing row " + id);
  }

  static JSONObject sample(
      Journal db, String scope, String target, String area, String text, boolean ok)
      throws Exception {
    JSONObject r = db.add("turn", text, scope, target, area, true, "");
    db.finishMobile(r.getString("id"), "ok " + text, ok);
    return r;
  }

  public static void main(String[] args) throws Exception {
    Journal db = new Journal(null);
    Peer p = new Peer();
    JSONObject q = db.add("turn", "独立对话", "", room, scene, true, "");
    String id = q.getString("id");
    check(find(db, id, "").getInt("waiting") == 2, "initial state");
    db.attach(p.pin);
    iterate(db, p);
    check(p.routes.isEmpty(), "No pending 2 uploads");
    Journal worker = new Journal(null);
    check(find(worker, id, p.pin).getInt("waiting") == 2, "Don't recover in-flight requests");
    worker.finishMobile(id, "直接回复", true);
    worker.finishMobile(id, "重复晚到失败", false);
    check(find(db, id, p.pin).getString("answer").equals("直接回复"), "CAS completion");
    check(db.latest("直接回复", p.pin, room).size() == 1, "Searchability");
    db.sync(p, new Journal.Progress(), () -> false);
    check(p.routes.isEmpty(), "No posting after cancellation");
    p.fail = 404;
    iterate(db, p);
    check(p.routes.equals(Arrays.asList("/v1/mobile-turns")), "POST mobile only");
    check(
        p.payload.length() == 7 && !p.payload.has("status") && p.payload.has("answer"),
        "Minimal fields");
    check(find(db, id, p.pin).getInt("waiting") == 3, "Retain mobile answer on 404");
    db.add("note", "待提交", p.pin, room, scene, false, "");
    p.fail = 0;
    iterate(db, p);
    check(
        p.routes.equals(Arrays.asList("/v1/mobile-turns", "/v1/messages")),
        "Legacy PC notes unaffected");
    SystemClock.now = 60002;
    iterate(db, p);
    check(
        p.routes.get(2).equals("/v1/mobile-turns") && p.submitted.get(2).equals(id),
        "Retry same ID");
    check(find(db, id, p.pin).getInt("waiting") == 0, "Synced mobile turn");
    JSONObject failed = sample(db, p.pin, room, scene, "失败", false);
    iterate(db, p);
    check(
        p.routes.size() == 3 && find(db, failed.getString("id"), p.pin).getInt("waiting") == -2,
        "Never retry failure");
    for (int i = 0; i < 6; i++) sample(db, p.pin, room, scene, "turn" + i, true);
    sample(db, "other-pc", room, scene, "wrong pin", true);
    sample(db, p.pin, "other-room", scene, "wrong room", true);
    sample(db, p.pin, room, "other-scene", "wrong scene", true);
    JSONObject current = db.add("turn", "history", p.pin, room, scene, true, "");
    long cutoff = current.getLong("created") + 100;
    current.put("created", cutoff);
    JSONObject future = sample(db, p.pin, room, scene, "too new", true);
    db.getWritableDatabase()
        .execSQL(
            "UPDATE items SET created=? WHERE id=?",
            new Object[] {cutoff + 1, future.getString("id")});
    List<JSONObject> history = db.mobileHistory(current);
    check(history.size() == 4, "History limit");
    for (int i = 0; i < 4; i++)
      check(
          history.get(i).getString("text").equals("turn" + (i + 2)),
          "Wrong chronological order:" + history);
    java.lang.reflect.Field opened = Journal.class.getDeclaredField("opened");
    opened.setAccessible(true);
    ((Set<?>) opened.get(null)).clear();
    JSONObject interrupted = find(new Journal(null), current.getString("id"), p.pin);
    check(
        interrupted.getInt("waiting") == -2 && interrupted.getString("status").equals("failed"),
        "Restart recovery");
    Journal.Progress progress = new Journal.Progress();
    db.sync(p, progress, () -> true);
    check(progress.more && progress.dirty, "Chained upload pages");
    iterate(db, p);
    check(db.outbox(p.pin, 3).isEmpty(), "Drain all queued replies");
    int count = p.submitted.size();
    JSONObject old = db.add("turn", "sent before lost response", p.pin, room, scene, false, "");
    p.response =
        new JSONObject()
            .put(
                "items",
                new JSONArray()
                    .put(
                        new JSONObject(old.toString()).put("status", "done").put("answer", "late")))
            .put("cursor", 55)
            .put("more", false);
    iterate(db, p);
    check(
        db.cursor(p.pin) == 55 && count == p.submitted.size(),
        "Pull previous receipts before retry");
    check(
        find(db, old.getString("id"), p.pin).getString("answer").equals("late"), "Lost ACK result");
    p.response.put("more", true);
    try {
      iterate(db, p);
      throw new AssertionError("Repeated page must not trigger a tight loop");
    } catch (JSONException expected) {
      check(db.cursor(p.pin) == 55, "Reject cursor regression");
    }
    Peer paired = new Peer();
    JSONObject greeting = db.add("turn", "你是谁", "", room, scene, false, "我是口袋渡鸦，你的个人语音助手。");
    String guestId = greeting.getString("id");
    check(greeting.getString("status").equals("done"), "Instant without PC or model");
    check(find(db, guestId, "").getInt("waiting") == Journal.ANSWERED, "Store as answered");
    check(db.latest("个人语音助手", "", room).size() == 1, "Search instant answer");
    db.attach(paired.pin);
    iterate(db, paired);
    iterate(db, paired);
    check(paired.routes.equals(Arrays.asList("/v1/mobile-turns")), "Only sync receipt once");
    check(paired.payload.getString("id").equals(guestId), "Same instant turn across devices");
    check(find(db, guestId, paired.pin).getInt("waiting") == 0, "Synced instant reply");
    db.getWritableDatabase().close();
    System.out.println(
        "PASS SQLite-backed Journal recovery, outbox, direct-only routing, 404, history isolation,"
            + " stale completion, retained ID, paging and replay");
  }
}
